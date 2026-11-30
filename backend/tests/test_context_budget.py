import json
import sqlite3

import pytest

from app import context, providers, rag, writing
from app.config import config
from app.storage import engine, workspace
from test_memory import save
from test_writing import create


def configure(monkeypatch, budget):
    cfg = config()
    cfg.token_budget = budget
    monkeypatch.setattr(writing, "config", lambda: cfg)
    return cfg


def test_setting_picker_matches_generation_timeline(client):
    turn = create(client)
    pending = client.post("/api/turns", json={"outline": "下一轮"}).raise_for_status().json()
    path = "memory/items/能力卡/万象归一.md"
    save(client, path, "# 万象归一").raise_for_status()

    older = client.get("/api/setting-files", params={"turn_id": turn["id"]}).raise_for_status().json()
    assert older["sequence"] == 1
    assert {"path": path, "reason": "从第 2 轮起可用"} in older["files"]
    refused = client.post(f"/api/turns/{turn['id']}/generate", json={"setting_files": [path]})
    assert refused.status_code == 422 and "从第 2 轮起可用" in refused.json()["detail"]

    upcoming = client.get("/api/setting-files", params={"turn_id": pending["id"]}).raise_for_status().json()
    assert upcoming["sequence"] == 2
    assert {"path": path, "reason": ""} in upcoming["files"]
    result = client.post(f"/api/turns/{pending['id']}/generate", json={"setting_files": [path]})
    assert path in result.raise_for_status().json()["versions"][0]["context_snapshot"]

    automatic = "memory/items/能力卡/自动引用.md"
    save(client, automatic, "---\nkeywords: [夏柔]\n---\n自动匹配").raise_for_status()
    cfg = config().model_dump(mode="json")
    assert cfg["restrict_manual_settings_by_turn"] is True
    cfg["restrict_manual_settings_by_turn"] = False
    assert client.put("/api/settings", json=cfg).raise_for_status().json()["restrict_manual_settings_by_turn"] is False
    assert client.get("/api/settings").json()["restrict_manual_settings_by_turn"] is False

    older = client.get("/api/setting-files", params={"turn_id": turn["id"]}).raise_for_status().json()
    assert {"path": path, "reason": ""} in older["files"]
    result = client.post(f"/api/turns/{turn['id']}/generate", json={"setting_files": [path]})
    snapshot = result.raise_for_status().json()["versions"][-1]["context_snapshot"]
    assert path in snapshot
    assert automatic not in snapshot

    stale = client.get("/api/setting-files", params={"turn_id": turn["id"]}).raise_for_status().json()
    assert any(item["path"] == path and "旧时间线" in item["reason"] for item in stale["files"])


def test_saving_latest_turn_preserves_settings_for_the_next_turn(client):
    turn = create(client)
    turn_url = f"/api/turns/{turn['id']}"
    path = "memory/items/能力卡/万象归一.md"
    event = "memory/events/本轮记录.md"
    save(client, path, "# 万象归一").raise_for_status()
    save(client, event, "记录本轮发生的事件").raise_for_status()
    checkpoint = client.post("/api/summaries/generate").raise_for_status().json()

    client.post(f"{turn_url}/edit", json={"output_text": "本轮修订后的正文"}).raise_for_status()

    assert client.get(f"/api/summaries/{checkpoint['id']}").json()["status"] == "stale"
    assert "旧时间线" in client.get(f"/api/memory/files/{event}").json()["notice"]
    assert client.get(f"/api/memory/files/{path}").json()["notice"] == ""
    current = client.get("/api/setting-files", params={"turn_id": turn["id"]}).json()
    assert {"path": path, "reason": "从第 2 轮起可用"} in current["files"]
    upcoming = client.get("/api/setting-files").raise_for_status().json()
    assert upcoming["sequence"] == 2
    assert {"path": path, "reason": ""} in upcoming["files"]
    pending = client.post("/api/turns", json={"outline": "下一轮"}).raise_for_status().json()
    result = client.post(f"/api/turns/{pending['id']}/generate", json={"setting_files": [path]})
    assert path in result.raise_for_status().json()["versions"][0]["context_snapshot"]

    client.post(f"{turn_url}/edit", json={"output_text": "事后改写第一轮"}).raise_for_status()
    assert "旧时间线" in client.get(f"/api/memory/files/{path}").json()["notice"]


@pytest.mark.parametrize(("text", "expected"), [
    ("", 0), ("灯火阑珊。", 5), ("Write the scene.", 6),
    ("第12345章：Gemini 2!", 9), ("😀", 2),
])
def test_local_estimate(text, expected):
    assert providers.estimate_tokens(text) == expected


def test_count_service_failure_is_estimated(client, monkeypatch):
    from pydantic import SecretStr

    cfg = config()
    cfg.generation_api_key = SecretStr("stub")

    def unavailable(*_, **kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr(providers, "gemini_client", unavailable)
    value, method = providers.count_tokens(cfg, "字 😀")
    assert method == "estimate" and value == providers.estimate_request("字 😀")
    monkeypatch.setattr(writing, "config", lambda: cfg)
    version = create(client)["versions"][0]
    assert version["context_report"]["token_count_method"] == "estimate"
    assert version["context_report"]["finish_reason"] is None


def test_p0_over_budget_does_not_create_version(client, monkeypatch):
    turn = client.post("/api/turns", json={"outline": "粗纲" * 300}).json()
    base = "/api/turns/" + turn["id"]
    configure(monkeypatch, 500)
    response = client.post(base + "/generate", json={})
    assert response.status_code == 422 and "P0 提示词与粗纲" in response.json()["detail"]
    assert client.get(base).json()["versions"] == []


def test_required_context_is_atomic(client, monkeypatch):
    cfg = configure(monkeypatch, 12000)
    paths = [
        "memory/world/a.md", "memory/world/b.md", "worldbook/a.md",
        "memory/characters/a.md", "memory/items/a.md",
    ]
    for key in paths:
        save(
            client, key, "---\nname: 不匹配\nkeywords: [门, 未出现]\n---\n全文结尾"
        ).raise_for_status()
    save(client, "memory/locations/no.md", "---\nname: 门\n---\n仅名称").raise_for_status()
    turn = create(client)
    snap = json.loads(turn["versions"][0]["context_snapshot"])
    assert all(key in context.render(snap) for key in paths)
    assert context.render(snap).count("全文结尾") == len(paths) and "仅名称" not in context.render(snap)
    base = "/api/turns/" + turn["id"]
    cfg.token_budget = 20
    monkeypatch.setattr(rag, "search", lambda *a, **k: pytest.fail("required budget failed first"))
    failed = client.post(base + "/generate", json={"outline": "门"})
    assert failed.status_code == 422
    for source in paths + ["prompts/system.md", "本轮粗纲"]:
        assert source in failed.json()["detail"]
    assert client.get(base).json() == turn


def test_rewrite_budget_and_regeneration(client, monkeypatch):
    requests, queries = [], []

    def generate(cfg, task):
        requests.append(task)
        return providers.GenerationResult("完整旧正文" * 20, 87, 42, 141, 12, "MAX_TOKENS")

    def search(db, root, query, valid, **options):
        queries.append(query)
        return []

    monkeypatch.setattr(providers, "generate", generate)
    monkeypatch.setattr(rag, "search", search)
    turn = create(client, "最初粗纲")
    first = turn["versions"][0]
    base = "/api/turns/" + turn["id"]
    cfg = configure(monkeypatch, 10)
    assert client.post(base + "/rewrite", json={"revision_prompt": "保留细节"}).status_code == 422
    assert len(requests) == 1 and queries == ["最初粗纲"]
    assert client.get(base).json()["versions"] == [first]
    cfg.token_budget = 12000
    second = client.post(base + "/generate", json={"outline": "全新粗纲"}).json()["versions"][1]
    assert queries == ["最初粗纲", "全新粗纲"] and "全新粗纲" in requests[-1]
    assert first["output_text"] not in requests[-1] and second["parent_id"] == first["id"]
    assert context.render(json.loads(second["context_snapshot"])) == requests[-1]
    assert first["context_snapshot"] != second["context_snapshot"]
    report = second["context_report"]
    assert report["preflight_count_method"] == "estimate" and report["prompt_token_count"] == 87
    assert report["hit_output_limit"] and report["thoughts_token_count"] == 12
    assert report["finish_reason"] == "MAX_TOKENS" and report["total_token_count"] == 141


def hit(file, line, text, distance, **extra):
    return dict(
        source_file=file, chunk_index=line, line_index=line, text=text, distance=distance, **extra
    )


def test_greedy_packing_and_final_recount(client, monkeypatch):
    for word in ("第一个", "第二个", "第三个"):
        create(client, word)
    configure(monkeypatch, 500)
    rows = [
        hit("b", 1, "较弱", 0.4),
        hit("a", 2, "后来", 0.2),
        hit("a", 1, "最初", 0.3),
        hit("z", 1, "过长" * 200, 0.1),
        hit("c", 1, "额外", 0.5),
    ]
    monkeypatch.setattr(rag, "search", lambda *a, **k: rows)
    monkeypatch.setattr(rag, "preferences", lambda _: rag.RagSettings(top_k=3))
    counted = []

    def count(cfg, text):
        counted.append(text)
        return (501 if "较弱" in text or "过长" in text else 50), "API"

    monkeypatch.setattr(providers, "count_tokens", count)
    version = create(client, "新轮")["versions"][0]
    report = version["context_report"]
    snap = json.loads(version["context_snapshot"])
    assert report["input_token_count"] == 50 and report["token_count_method"] == "API"
    assert context.render(snap) in counted
    assert snap["检索记忆"] == "[a]\n最初\n\n[a]\n后来\n\n[c]\n额外"
    assert [v["reason"] for v in report["excluded"]] == [
        "Gemini 复核完整请求超过预算",
        "Gemini 复核完整请求超过预算",
    ]
    assert snap["最近剧情"].index("第一个") < snap["最近剧情"].index("第三个")


def test_real_candidate_pool_can_fill_past_oversize_hit(client, monkeypatch):
    prefs = client.get("/api/rag/settings").json()
    client.put("/api/rag/settings", json={**prefs, "top_k": 1, "candidate_k": 3}).raise_for_status()
    key = "memory/events/day.md"
    save(
        client, key, "- [事件] 最强" + "长" * 1000 + "\n- [关系] 次选\n- [人物] 无关"
    ).raise_for_status()

    def vectors(texts, *_):
        return [
            [0.0, 1.0] if "无关" in t else [1.0, 0.1] if "次选" in t else [1.0, 0.0] for t in texts
        ]

    monkeypatch.setattr(rag, "encode", vectors)
    client.post("/api/rag/rebuild").raise_for_status()
    configure(monkeypatch, 500)
    monkeypatch.setattr(providers, "count_tokens", lambda _, task: (600 if "最强" in task else 60, "API"))
    version = create(client)["versions"][0]
    assert json.loads(version["context_snapshot"])["检索记忆"] == f"[{key}]\n- [关系] 次选"
    assert {r["reason"] for r in version["context_report"]["excluded"]} == {
        "Gemini 复核完整请求超过预算",
        "距离阈值",
    }


def test_recount_removes_rag_before_older_recent_turns(client, monkeypatch):
    create(client, "旧轮")
    create(client, "近轮")
    configure(monkeypatch, 500)
    monkeypatch.setattr(rag, "search", lambda *a, **k: [hit("a", 1, "历史", 0.1)])
    measurements = []

    def count(cfg, task):
        measurements.append(task)
        return (900 if "定稿 旧轮" in task else 45), "API"

    monkeypatch.setattr(providers, "count_tokens", count)
    version = create(client, "新轮")["versions"][0]
    snap = json.loads(version["context_snapshot"])
    assert snap["最近剧情"] == "第 2 轮\n定稿 近轮" and "历史" in snap["检索记忆"]
    assert context.render(snap) in measurements


def test_refill_recent_and_rag_then_report_usage(client, monkeypatch):
    create(client, "旧" * 100)
    create(client, "新" * 100)
    configure(monkeypatch, 100)
    monkeypatch.setattr(rag, "search", lambda *a, **k: [hit("a", 1, "往事" * 80, 0.1)])
    measured = {}

    def count(cfg, task):
        n = 75 + 10 * task.count("定稿") + 10 * ("往事" in task)
        # The older turn is too expensive even without RAG.
        n += 20 * ("旧旧" in task)
        measured[task] = n
        return n, "API"

    def generate(cfg, task):
        assert measured[task] == 95 <= cfg.token_budget
        return providers.GenerationResult("新正文", prompt_token_count=96)

    monkeypatch.setattr(providers, "count_tokens", count)
    monkeypatch.setattr(providers, "generate", generate)
    version = create(client, "结局")["versions"][0]
    report = version["context_report"]
    assert report["local_input_estimate"] > 100
    assert report["preflight_token_count"] == 95 and report["prompt_token_count"] == 96
    assert [i["source"] for i in report["selected"] if not i["required"]] == ["第 2 轮", "a"]
    assert [(i["source"], i["reason"]) for i in report["excluded"]] == [
        ("第 1 轮", "Gemini 复核完整请求超过预算")
    ]
    for category in ("最近剧情", "检索记忆"):
        assert report["categories"][category] == sum(
            i["estimated_tokens"] for i in report["selected"] if i["category"] == category
        )


def test_refill_limits_remote_trials(client, monkeypatch):
    configure(monkeypatch, 500)
    hits = [hit(str(i), 1, "记忆", i / 1000) for i in range(100)]
    monkeypatch.setattr(rag, "search", lambda *a, **k: hits)
    calls = []

    def count(cfg, task):
        calls.append(task)
        return (501 if "【检索记忆】" in task else 40), "API"

    monkeypatch.setattr(providers, "count_tokens", count)
    version = create(client)["versions"][0]
    assert len(calls) <= 1 + context.MAX_OPTIONAL_COUNTS
    assert len(calls) == len(set(calls))
    assert context.render(json.loads(version["context_snapshot"])) == calls[0]
    assert version["context_report"]["excluded"][-1]["reason"] == "复核次数已达上限，未逐条确认"


def test_outage_during_refill_keeps_verified_recent_turn(client, monkeypatch):
    create(client, "旧")
    create(client, "新")
    configure(monkeypatch, 100)
    calls = []

    def count(cfg, task):
        calls.append(task)
        if "定稿 旧" in task:
            return 20, "estimate"
        return (98 if "定稿 新" in task else 96), "API"

    monkeypatch.setattr(providers, "count_tokens", count)
    version = create(client, "结局")["versions"][0]
    report = version["context_report"]
    assert context.render(json.loads(version["context_snapshot"])) == calls[1]
    assert report["preflight_token_count"] == 98 and report["preflight_count_method"] == "API"
    assert [(u["source"], u["reason"]) for u in report["excluded"]] == [
        ("第 1 轮", "计数接口不可用，沿用已复核请求")
    ]


def test_offline_exclusion_is_reported_as_estimate(client, monkeypatch):
    create(client, "远" * 600)
    configure(monkeypatch, 500)
    version = create(client, "结局")["versions"][0]
    report = version["context_report"]
    assert report["preflight_count_method"] == "estimate"
    assert report["preflight_token_count"] == report["local_input_estimate"] <= 500
    assert [(u["source"], u["reason"]) for u in report["excluded"]] == [
        ("第 1 轮", "本地估算超过预算")
    ]


def test_story_order(client, monkeypatch):
    rows = [
        hit("z", 1, "丙", 0.05),
        hit("b", 5, "乙", 0.1, story_sequence=20),
        hit("z", 8, "丁", 0.15),
        hit("a", 4, "甲", 0.2, story_sequence=10),
        hit("c", 2, "戊", 0.3),
    ]
    monkeypatch.setattr(rag, "search", lambda *a, **k: rows)
    snap = json.loads(create(client)["versions"][0]["context_snapshot"])
    assert snap["检索记忆"] == "[a]\n甲\n\n[b]\n乙\n\n[c]\n戊\n\n[z]\n丙\n\n[z]\n丁"


def test_memory_lines_and_legacy_index(client, monkeypatch):
    key = "memory/summaries/story.md"
    types = ["事件", "人物", "关系", "认知", "世界", "未解决", "更正"]
    lines = [f"- [{kind}] 记录。" for kind in types]
    save(
        client,
        key,
        "---\ncharacters: [甲]\nstory_sequence: 12\n---\n\n"
        + "\n".join(lines + ["- [未知] 待修", "- [事件] 长句开头。第二句。"]),
    ).raise_for_status()
    save(
        client, "memory/events/old.yaml", "events:\n  - name: before\n  - name: after"
    ).raise_for_status()
    prefs = client.get("/api/rag/settings").json()
    client.put("/api/rag/settings", json={**prefs, "chunk_size": 12}).raise_for_status()
    inputs = []

    def embed(texts, *_):
        inputs.extend(texts)
        return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(rag, "encode", embed)
    index = client.post("/api/rag/rebuild").json()
    assert any(f"{key}:13" in warning for warning in index["warnings"])
    assert any("甲" in text and "更正" in text for text in inputs)
    rows = client.get("/api/rag/chunks").json()["items"]
    typed = sorted(
        (r for r in rows if r["metadata"]["source_file"] == key),
        key=lambda r: r["metadata"]["chunk_index"],
    )
    assert [r["text"] for r in typed[:7]] == lines
    assert [r["metadata"]["memory_type"] for r in typed[:7]] == types
    assert [r["metadata"]["line_index"] for r in typed[:7]] == list(range(6, 13))
    a, b = typed[-2:]
    assert a["text"] == "- [事件] 长句开头。" and b["text"] == "- [事件] 第二句。"
    assert a["metadata"]["memory_id"] == b["metadata"]["memory_id"]
    assert a["metadata"]["part_index"] == 0 and b["metadata"]["part_index"] == 1
    assert a["metadata"]["line_index"] == b["metadata"]["line_index"] == 14
    assert a["metadata"]["story_sequence"] == 12
    assert {
        r["metadata"]["line_index"] for r in rows if r["metadata"]["source_file"].endswith(".yaml")
    } == {2, 3}
    assert list(rag.chunks(key, "\n \n")) == []


def test_no_new_memory(client, monkeypatch):
    create(client)
    monkeypatch.setattr(providers, "summarize", lambda *_: providers.SummaryResult(""))
    cp = client.post("/api/summaries/generate").json()
    assert cp["draft_file"] == "" and client.get("/api/summaries/status").json()["pending"] == 0
    assert not list((workspace() / "memory/drafts").iterdir())
    assert client.post("/api/rag/rebuild").json()["chunks"] == 0


def test_migration_preserves_versions_and_is_repeatable(client):
    turn = create(client)
    base = "/api/turns/" + turn["id"]
    versions = client.post(base + "/rewrite", json={"revision_prompt": "改写"}).json()["versions"]
    checkpoint = client.post("/api/summaries/generate").json()
    root = workspace()
    engine(root).dispose()
    engine.cache_clear()
    # This is the temporary project created by the client fixture.
    with sqlite3.connect(root / "database/novel.db") as db:
        db.execute("ALTER TABLE generations DROP COLUMN context_report")
        db.execute("ALTER TABLE checkpoints DROP COLUMN input_report")
    for _ in range(2):
        actual = client.get(base).json()["versions"]
        assert actual == [{**v, "context_report": None} for v in versions]
        assert client.get("/api/summaries/" + checkpoint["id"]).json() == {
            **checkpoint, "input_report": None
        }
        engine(root).dispose()
        engine.cache_clear()
    assert client.post(
        base + "/select-version", json={"generation_id": versions[0]["id"]}
    ).is_success
