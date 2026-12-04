import json
from concurrent.futures import ThreadPoolExecutor
from shutil import copytree
from threading import Event
from sqlite3 import connect

import pytest
from fastapi import HTTPException
from pydantic import HttpUrl, SecretStr

from app import feedback, feedback_api, providers, writing
from app.config import config
from app.context import CONSTRAINT_CATEGORY, CONSTRAINT_VERSION_KEY
from app.feedback_diff import analysis_change, compare
from app.storage import (FEEDBACK_UPDATE, FeedbackAnalysis, Generation,
                         Turn, WritingExperience, transaction, workspace)
from test_writing import create


@pytest.mark.parametrize(("before", "after", "types"), [
    ("原文", "原文", []),
    (" 门开了。\r\n\r\n她进屋。", "门 开 了。她进屋。", []),
    ("开头\n结尾", "开头\n新增段落\n结尾", ["insert"]),
    ("开头\n删除段落\n结尾", "开头\n结尾", ["delete"]),
    ("开头\n老段一\n老段二\n结尾", "开头\n新段一\n新段二\n结尾", ["replace"]),
    ("开头\n红\n中间\n黑\n结尾", "开头\n绿\n中间\n白\n结尾", ["replace"]),
    ("", "", []),
    ("", "全新", ["insert"]),
    ("原有", "", ["delete"]),
    ("旧" * 4000, "新" * 4000, ["replace"]),
])
def test_diff_blocks(before, after, types):
    blocks = compare(before, after, "turn")
    assert [block["change_type"] for block in blocks if "diff_id" in block] == types
    if types and before.startswith("开头"):
        assert blocks[0]["after"] == "开头" and blocks[-1]["after"] == "结尾"
        assert blocks[1]["context_before"] == "开头" and blocks[1]["context_after"] == "结尾"


def test_chinese_local_edit_in_long_paragraph():
    beginning = "灯下，她放轻了脚步。" * 350
    suffix = "她等他回过头。" * 350
    before = beginning + "犹豫" + suffix
    after = beginning + "笃定" + suffix
    [block] = compare(before, after, "turn")
    [edit] = block["inline"]
    assert before[edit["start"]:edit["end"]] == "犹豫"
    assert after[edit["after_start"]:edit["after_end"]] == "笃定"
    assert block["before"] == before and block["after"] == after
    [fragment] = analysis_change(block)["fragments"]
    assert len(fragment["before"]) == len(fragment["after"]) == 162
    assert fragment["before"][80:82] == "犹豫" and fragment["after"][80:82] == "笃定"


@pytest.fixture
def feedback_cfg(client, monkeypatch):
    cfg = config().model_copy(update={
        "feedback_model": "test-feedback",
        "feedback_api_key": SecretStr("test-key"),
        "feedback_base_url": HttpUrl("http://127.0.0.1:9000/v1"),
    })
    monkeypatch.setattr(feedback, "config", lambda: cfg)
    monkeypatch.setattr(feedback_api, "config", lambda: cfg)
    return cfg


def edit(client, turn, body):
    return client.post(
        f"/api/turns/{turn['id']}/edit", json={"output_text": body},
    ).raise_for_status().json()


def preview(client, *turns, note=""):
    return client.post("/api/feedback/preview", json={
        "turn_ids": [turn["id"] for turn in turns], "author_note": note,
    }).raise_for_status().json()


def confirm(client, prepared):
    return client.post("/api/feedback/analyses", json={
        "turn_ids": [turn["turn_id"] for turn in prepared["turns"]],
        "fingerprint": prepared["fingerprint"], "author_note": prepared["author_note"],
    })


def test_preview_selects_only_current_branch_and_refreshes_after_rollback(client, feedback_cfg, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("版本编辑、轮次选择和预览不能调用反馈模型")

    monkeypatch.setattr(providers, "summarize", forbidden)
    first = create(client)
    second = create(client, "第二轮粗纲")
    assert preview(client, first)["turns"][0]["status"] == "ai_selected"
    first_edit = edit(client, first, "第一版手改")
    manual = edit(client, first, "第二版手改")
    assert preview(client, first)["turns"][0]["source"]["id"] == first["selected_generation_id"]
    rewrite = client.post(
        f"/api/turns/{first['id']}/rewrite", json={"revision_prompt": "改写"},
    ).raise_for_status().json()
    after_rewrite = edit(client, first, "重写以后手改")
    [row] = preview(client, first)["turns"]
    assert row["source"]["id"] == rewrite["selected_generation_id"]
    assert row["target"]["id"] == after_rewrite["selected_generation_id"]
    client.post(f"/api/turns/{first['id']}/select-version", json={
        "generation_id": first_edit["selected_generation_id"],
    }).raise_for_status()
    edit(client, second, "第二轮手改")
    both = preview(client, second, first)
    assert [row["turn_id"] for row in both["turns"]] == [first["id"], second["id"]]
    assert both["turns"][0]["source"]["id"] == first["selected_generation_id"]
    assert both["turns"][0]["target"]["id"] != manual["selected_generation_id"]
    assert preview(client, second)["selected_turns"] == 1
    assert preview(client)["selected_turns"] == 0
    assert client.get("/api/feedback/analyses").json() == []
    client.post("/api/history/rollback", json={"turn_id": first["id"]}).raise_for_status()
    assert confirm(client, both).status_code == 409
    assert preview(client, second)["turns"][0]["turn_status"] == "archived"


def test_missing_baseline_and_stale_selection_block_before_model(client, feedback_cfg, monkeypatch):
    monkeypatch.setattr(providers, "summarize", lambda *_, **kwargs: pytest.fail("未确认该版本"))
    turn = create(client)
    edit(client, turn, "已预览的内容")
    prior = preview(client, turn)
    feedback_cfg.feedback_protocol = "generate_content"
    assert confirm(client, prior).status_code == 409
    feedback_cfg.feedback_protocol = "chat_completions"
    edit(client, turn, "不同的内容")
    assert confirm(client, prior).status_code == 409
    with transaction(workspace()) as db:
        row = db.get(Turn, turn["id"])
        orphan = Generation(turn_id=row.id, kind="edit", version=99, outline=row.outline,
                            output_text="导入的手稿", context_snapshot="{}", model_name="manual")
        db.add(orphan)
        db.flush()
        row.selected_generation_id = orphan.id
    current = preview(client, turn)
    assert current["turns"][0]["status"] == "missing_baseline"
    assert confirm(client, current).status_code == 422


def test_legacy_reflection_backfill_edit_and_archive(client):
    root = workspace()
    with transaction(root) as db:
        row = FeedbackAnalysis(selection=[], diff_data={}, model_name="mock", result={
            "analysis_summary": "第一段\n\n第二段", "observations": [],
            "candidate_experiences": [], "ignored_changes": [],
        })
        db.add(row)
        db.flush()
        identifier = row.id

    detail = f"/api/feedback/analyses/{identifier}"
    tree = client.get("/api/memory/tree").raise_for_status().json()
    [path] = [entry["path"] for entry in tree if entry["path"].startswith("memory/reflections/")]
    assert client.get(detail).json()["summary_file"] == path
    endpoint = f"/api/memory/files/{path}"
    original = client.get(endpoint).raise_for_status().json()
    assert original["content"] == "第一段\n\n第二段\n"
    edited = "作者修改后的总结\n"
    client.put(endpoint, json={"content": edited, "expected_hash": original["fingerprint"]}).raise_for_status()
    client.get("/api/memory/tree").raise_for_status()
    record = client.get(detail).raise_for_status().json()
    assert record["summary_text"] == edited
    assert record["archived_report"]["analysis_summary"] == "第一段\n\n第二段"

    archived = client.delete(endpoint).raise_for_status().json()["path"]
    assert (root / archived).read_text("utf-8") == edited
    assert {"path": path, "folder": False} not in client.get("/api/memory/tree").json()
    assert client.get(detail).json()["summary_file"] is None


CONSTRAINTS = "/api/feedback/constraints"
ANALYSES = "/api/feedback/analyses"
KNOWLEDGE = "当使用限知视角且人物尚未识别地点时，应以人物可感知的特征指称该地点。"
NUMBERS = "当物品数量受到消耗或补充影响时，应核对前文余额与本次增减。"


def current(client):
    return client.get(CONSTRAINTS).raise_for_status().json()["current"]


def save(client, markdown, base=None):
    return client.put(CONSTRAINTS, json={"base_version_id": base, "markdown": markdown})


def review(client, record, decision):
    return client.post(f"{ANALYSES}/{record['id']}/review", json={"decision": decision})


def ai_edit(client, monkeypatch, before, after, outline="进入陌生地点"):
    tasks = []

    def generate(cfg, task):
        tasks.append(task)
        return providers.GenerationResult(before)

    monkeypatch.setattr(providers, "generate", generate)
    turn = create(client, outline)
    edit(client, turn, after)
    return turn, tasks


def model(monkeypatch, update):
    tasks = []

    def summarize(cfg, task, *, use):
        assert use == "feedback" and cfg.feedback_model == "test-feedback"
        tasks.append(task)
        data = json.loads(task.split(feedback.UPDATE_INPUT, 1)[1])
        assert set(data) == {"diffs", "author_note", "current_constraints_markdown"}
        response = update(data)
        return providers.SummaryResult(response, 100, 50, 150, 10)

    monkeypatch.setattr(providers, "summarize", summarize)
    return tasks


def test_single_prompt_is_per_project_excluded_from_generation_and_invalidates_preview(
    client, feedback_cfg, monkeypatch,
):
    client.post("/api/projects", json={"id": "other", "name": "另一部小说"}).raise_for_status()
    turn, _ = ai_edit(client, monkeypatch, "原文", "手改")
    ready = preview(client, turn)
    endpoint = f"/api/memory/files/{FEEDBACK_UPDATE}"
    original = client.get(endpoint).raise_for_status().json()
    other_copy = workspace("other") / FEEDBACK_UPDATE
    other_copy.unlink()
    assert client.get(endpoint + "?project_id=other").json()["content"] == original["content"]
    assert FEEDBACK_UPDATE not in {item["path"] for item in client.get("/api/generation-prompts").json()}
    for retired in ("feedback_observe.md", "feedback_integrate.md"):
        assert not (workspace("other") / "prompts" / retired).exists()
    client.put(endpoint, json={
        "content": "补充写作要求\n" + original["content"], "expected_hash": original["fingerprint"],
    }).raise_for_status()
    assert confirm(client, ready).status_code == 409
    ready = preview(client, turn)
    assert confirm(client, {**ready, "author_note": "更改说明"}).status_code == 409
    current_version = save(client, "手动保存").raise_for_status().json()
    assert confirm(client, ready).status_code == 409
    assert preview(client, turn)["base_version_id"] == current_version["id"]


def test_learning_repeats_once_per_request_using_only_latest_confirmed_document(
    client, feedback_cfg, monkeypatch,
):
    note = "她还没有识别这个地点。"
    one, _ = ai_edit(client, monkeypatch, "她看见青石码头。", "她看见水边的石阶。")
    first_doc = "# 写作约束\n\n" + KNOWLEDGE + "\n"
    second_doc = first_doc + "\n" + NUMBERS + "\n"

    def first(data):
        assert data["current_constraints_markdown"] == ""
        assert data["author_note"] == note
        assert [item["change"]["diff_id"] for item in data["diffs"]] == [one["id"] + ":1"]
        assert data["diffs"][0]["outline"] == "进入陌生地点"
        return first_doc

    tasks = model(monkeypatch, first)
    record = confirm(client, preview(client, one, note=note)).raise_for_status().json()
    assert len(tasks) == 1
    assert record["status"] == "pending" and record["proposed_markdown"] == first_doc
    assert record["raw_response"] == first_doc and record["archived_report"] is None
    assert record["usage"]["total_tokens"] == 150 and record["author_note"] == note
    assert record["selection"][0]["source_generation_id"] == one["selected_generation_id"]
    assert record["diff_data"]["turns"][0]["blocks"]
    assert "+" + KNOWLEDGE in record["document_diff"]
    assert current(client) is None
    confirmed = review(client, record, "confirm").raise_for_status().json()
    first_version = current(client)
    assert confirmed["constraint_version_id"] == first_version["id"] and first_version["version"] == 1
    assert review(client, record, "confirm").status_code == 409

    two, second_tasks = ai_edit(client, monkeypatch, "背包剩五袋干粮。", "背包剩四袋干粮。", outline="检查行囊")
    assert first_doc in second_tasks[-1]
    assert json.loads(two["versions"][0]["context_snapshot"])[CONSTRAINT_VERSION_KEY] == first_version["id"]

    def second(data):
        assert data["current_constraints_markdown"] == first_doc
        assert data["author_note"] == ""
        assert [item["change"]["diff_id"] for item in data["diffs"]] == [two["id"] + ":1"]
        assert "青石码头" not in json.dumps(data, ensure_ascii=False)
        return second_doc

    tasks = model(monkeypatch, second)
    ready = preview(client, two)
    record = confirm(client, ready).raise_for_status().json()
    assert len(tasks) == 1 and record["base_version_id"] == first_version["id"]
    assert record["proposed_markdown"] == second_doc and "+" + NUMBERS in record["document_diff"]
    rejected = review(client, record, "reject").raise_for_status().json()
    assert rejected["status"] == "rejected" and current(client) == first_version
    assert client.get(f"{ANALYSES}/{record['id']}").json() == rejected

    record = confirm(client, ready).raise_for_status().json()
    assert len(tasks) == 2
    resolved = review(client, record, "confirm").raise_for_status().json()
    active = current(client)
    assert resolved["constraint_version_id"] == active["id"] and active["version"] == 2
    new = create(client, "沿岸前行")["versions"][0]
    snapshot = json.loads(new["context_snapshot"])
    assert snapshot[CONSTRAINT_CATEGORY] == second_doc and snapshot[CONSTRAINT_VERSION_KEY] == active["id"]
    assert second_doc in second_tasks[-1] and active["id"] not in second_tasks[-1]
    rewritten = client.post(f"/api/turns/{two['id']}/rewrite", json={
        "revision_prompt": "再改一版",
    }).raise_for_status().json()["versions"]
    assert rewritten[0]["context_snapshot"] == two["versions"][0]["context_snapshot"]
    old_snapshot = json.loads(rewritten[0]["context_snapshot"])
    revised_snapshot = json.loads(rewritten[-1]["context_snapshot"])
    assert revised_snapshot[CONSTRAINT_VERSION_KEY] == active["id"]
    assert revised_snapshot[CONSTRAINT_CATEGORY] == second_doc
    for key in old_snapshot.keys() - {CONSTRAINT_CATEGORY, CONSTRAINT_VERSION_KEY}:
        assert revised_snapshot[key] == old_snapshot[key]
    assert CONSTRAINT_CATEGORY not in json.loads(one["versions"][0]["context_snapshot"])


@pytest.mark.parametrize(("before", "after", "old"), [
    ("她经过购物中心。\n她到了家。", "她到了家。", ""),
    ("库存还剩五袋。", "库存还剩四袋。", "在开篇明确叙事视角。\n"),
    ("气味攻击了她的鼻腔。", "她闻到一股刺鼻的气味。", "在开篇明确叙事视角。  \n"),
    ("她看见青石码头。", "她看见水边的石阶。", KNOWLEDGE + "\n"),
    ("她看见青石码头。", "她看见水边的石阶。", "采用明确的地点名称。\n"),
])
def test_same_markdown_does_not_create_proposal(client, feedback_cfg, monkeypatch, before, after, old):
    base = save(client, old).raise_for_status().json() if old else None
    turn, _ = ai_edit(client, monkeypatch, before, after)
    tasks = model(monkeypatch, lambda data: data["current_constraints_markdown"])
    record = confirm(client, preview(client, turn)).raise_for_status().json()
    assert len(tasks) == 1
    assert record["status"] == "no_change" and record["document_diff"] == ""
    assert record["proposed_markdown"] == old
    assert record["constraint_version_id"] == (base["id"] if base else None)
    assert review(client, record, "confirm").status_code == 409 and current(client) == base
    assert client.get("/api/feedback/turns").json()[0]["analyzed"]


def test_budget_counts_whole_request_without_batching(client, feedback_cfg, monkeypatch):
    first, _ = ai_edit(client, monkeypatch, "甲" * 500, "乙" * 500)
    second, _ = ai_edit(client, monkeypatch, "丙" * 500, "丁" * 500)
    base = save(client, "# 约束\n\n核对物品状态。\n").raise_for_status().json()
    tasks = model(monkeypatch, lambda data: "# 约束\n\n" + NUMBERS + "\n")
    single = preview(client, first)
    feedback_cfg.feedback_token_budget = single["estimated_input_tokens"] + feedback_cfg.feedback_max_output_tokens
    blocked = preview(client, first, second)
    assert blocked["estimated_input_tokens"] > single["estimated_input_tokens"]
    assert "缩小分析范围" in blocked["blocked_reason"]
    assert confirm(client, blocked).status_code == 422 and not tasks
    ready = preview(client, first)
    assert not ready["blocked_reason"]
    record = confirm(client, ready).raise_for_status().json()
    assert record["status"] == "pending"
    assert len(tasks) == 1
    assert json.loads(tasks[0].split(feedback.UPDATE_INPUT, 1)[1])["current_constraints_markdown"] == base["markdown"]
    assert providers.estimate_request(tasks[0]) == ready["estimated_input_tokens"]

    feedback_cfg.feedback_token_budget = blocked["estimated_input_tokens"] + feedback_cfg.feedback_max_output_tokens
    tasks.clear()
    record = confirm(client, preview(client, first, second)).raise_for_status().json()
    assert record["status"] == "pending" and len(tasks) == 1
    payload = json.loads(tasks[0].split(feedback.UPDATE_INPUT, 1)[1])
    assert [entry["turn_id"] for entry in payload["diffs"]] == [first["id"], second["id"]]


@pytest.mark.parametrize("failure", ["truncated", "provider", "empty", "too_long"])
def test_request_failure_archives_diagnostics_without_a_proposal(client, feedback_cfg, monkeypatch, failure):
    turn, _ = ai_edit(client, monkeypatch, "原文", "手改")
    base = save(client, KNOWLEDGE).raise_for_status().json()
    tasks = []

    def summarize(cfg, task, *, use):
        tasks.append(task)
        if failure == "provider":
            raise HTTPException(503, "暂时不可用")
        if failure == "truncated":
            return providers.SummaryResult("# 约束", incomplete_reason="length")
        if failure == "too_long":
            return providers.SummaryResult("字" * 100_001)
        return providers.SummaryResult("")

    monkeypatch.setattr(providers, "summarize", summarize)
    response = confirm(client, preview(client, turn))
    assert len(tasks) == 1 and response.status_code == (503 if failure == "provider" else 201)
    item, = client.get(ANALYSES).json()
    record = client.get(f"{ANALYSES}/{item['id']}").json()
    assert record["status"] == "failed" and record["error"]
    assert record["proposed_markdown"] is None and current(client) == base
    assert review(client, record, "confirm").status_code == 409
    assert not client.get("/api/feedback/turns").json()[0]["analyzed"]


def test_inflight_analysis_and_stale_proposal_are_protected(client, feedback_cfg, monkeypatch):
    entered, release = Event(), Event()
    first, _ = ai_edit(client, monkeypatch, "原文", "手改")

    def update(data):
        assert data["current_constraints_markdown"] == ""
        entered.set()
        assert release.wait(10)
        return KNOWLEDGE

    tasks = model(monkeypatch, update)
    ready = preview(client, first)
    with ThreadPoolExecutor() as workers:
        request = workers.submit(confirm, client, ready)
        try:
            assert entered.wait(10)
            assert confirm(client, ready).status_code == 409
            active = save(client, "手动保存").raise_for_status().json()
        finally:
            release.set()
        record = request.result().raise_for_status().json()
    assert len(tasks) == 1 and record["stale"] and record["base_version_id"] is None
    assert review(client, record, "confirm").status_code == 409
    assert review(client, record, "reject").status_code == 200
    assert current(client) == active


def test_archived_two_stage_proposal_remains_reviewable(client, feedback_cfg, monkeypatch):
    report = {"observations": [{"diff_id": "历史", "note": "旧报告"}], "integration": {
        "updated_constraints_markdown": KNOWLEDGE, "updated": True,
    }}
    with transaction(workspace()) as db:
        row = FeedbackAnalysis(
            selection=[], diff_data={"author_note": "旧说明"}, model_name="mock", result=report,
            status="pending", source="learning",
        )
        db.add(row)
        db.flush()
        identifier = row.id
    record = client.get(f"{ANALYSES}/{identifier}").raise_for_status().json()
    assert record["archived_report"] == report and record["author_note"] == "旧说明"
    assert record["proposed_markdown"] == KNOWLEDGE
    assert review(client, record, "confirm").raise_for_status().json()["status"] == "confirmed"
    turn, _ = ai_edit(client, monkeypatch, "原文", "手改")
    tasks = model(monkeypatch, lambda data: data["current_constraints_markdown"])
    assert confirm(client, preview(client, turn)).raise_for_status().json()["status"] == "no_change"
    assert len(tasks) == 1 and KNOWLEDGE in tasks[0]
    assert "旧报告" not in tasks[0] and "旧说明" not in tasks[0]


def test_manual_versions_restore_and_project_isolation(client):
    one = save(client, "第一版").raise_for_status().json()
    assert save(client, "过期修改").status_code == 409
    two = save(client, "第二版", one["id"]).raise_for_status().json()
    url = f"{CONSTRAINTS}/versions/{one['id']}/restore"
    assert client.post(url, json={"base_version_id": one["id"]}).status_code == 409
    restored = client.post(url, json={"base_version_id": two["id"]}).raise_for_status().json()
    assert restored["version"] == 3 and restored["restored_from_id"] == one["id"]
    assert restored["markdown"] == one["markdown"]
    versions = client.get(f"{CONSTRAINTS}/versions").json()
    assert [item["active"] for item in versions] == [True, False, False]
    assert client.get(f"{CONSTRAINTS}/versions/{one['id']}").json()["markdown"] == "第一版"
    client.post("/api/projects", json={"id": "other", "name": "另一部小说"}).raise_for_status()
    assert client.get(CONSTRAINTS + "?project_id=other").json()["current"] is None
    assert client.get(f"{CONSTRAINTS}/versions/{one['id']}?project_id=other").status_code == 404


def test_existing_schema_migration_and_legacy_import_require_review(client, tmp_path):
    root = workspace()
    path = tmp_path / "projects" / "legacy-book" / "database" / "novel.db"
    path.parent.mkdir(parents=True)
    (path.parent.parent / "project.json").write_text('{"id":"legacy-book","name":"old"}', encoding="utf-8")
    copytree(root / "prompts", path.parent.parent / "prompts")
    with connect(path) as db:
        db.execute("""CREATE TABLE feedback_analyses (
            id TEXT PRIMARY KEY, selection JSON, diff_data JSON, raw_response TEXT,
            result JSON, model_name TEXT, usage JSON, error TEXT, created_at TEXT
        )""")
        db.execute("""INSERT INTO feedback_analyses VALUES
            ('old', '[]', '{}', '{}', '{"analysis_summary":"archived"}', 'DeepSeek', NULL, '', '2026-11-30')""")
    project = workspace("legacy-book")
    with transaction(project) as db:
        assert db.get(FeedbackAnalysis, "old").status == "legacy"
        db.add_all(WritingExperience(title=status, category="测试", rule=rule, applicability="", exceptions="",
                                     status=status, evidence=[]) for status, rule in [
            ("approved", "可审核的约束"), ("pending", "未确认规则"), ("rejected", "已拒绝规则"),
            ("disabled", "已停用规则"),
        ])
    params = {"project_id": "legacy-book"}
    legacy = client.get(ANALYSES + "/old", params=params).raise_for_status().json()
    assert legacy["archived_report"]["analysis_summary"] == "archived"
    assert client.get(CONSTRAINTS, params=params).json() == {"current": None, "legacy_available": True}
    first = create(client, pid="legacy-book")["versions"][0]
    assert CONSTRAINT_CATEGORY not in json.loads(first["context_snapshot"])
    record = client.post(CONSTRAINTS + "/import-legacy", params=params).raise_for_status().json()
    markdown = record["proposed_markdown"]
    assert "可审核的约束" in markdown
    assert all(rule not in markdown for rule in ("未确认规则", "已拒绝规则", "已停用规则"))
    assert client.get(CONSTRAINTS, params=params).json()["current"] is None
    assert client.post(CONSTRAINTS + "/import-legacy", params=params).status_code == 409
    client.post(f"{ANALYSES}/{record['id']}/review", params=params, json={"decision": "confirm"}).raise_for_status()
    assert client.get(CONSTRAINTS, params=params).json()["current"]["markdown"] == markdown
    assert client.get(CONSTRAINTS).json()["current"] is None
    with transaction(project) as db:
        assert db.query(WritingExperience).count() == 4


def test_constraints_are_required_and_analysis_switch_does_not_disable_them(client, monkeypatch):
    cfg = config()
    cfg.token_budget = 1800
    monkeypatch.setattr(writing, "config", lambda: cfg)
    active = save(client, "汉" * 3000).raise_for_status().json()
    turn = client.post("/api/turns", json={"outline": "粗纲"}).raise_for_status().json()
    response = client.post(f"/api/turns/{turn['id']}/generate", json={})
    assert response.status_code == 422 and "写作约束" in response.json()["detail"]
    active = save(client, "遵守视角", active["id"]).raise_for_status().json()
    client.put("/api/feedback/settings", json={"enabled": False}).raise_for_status()
    version = create(client)["versions"][0]
    assert json.loads(version["context_snapshot"])[CONSTRAINT_VERSION_KEY] == active["id"]
