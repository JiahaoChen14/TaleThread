from threading import Event

from fastapi import HTTPException
from app import history, providers
from app.storage import workspace
from test_writing import create


def options(c, **changes):
    cfg = c.get("/api/settings").json()
    for field in ("generation_configured", "summary_configured", "feedback_configured", "warning"):
        cfg.pop(field, None)
    c.put("/api/settings", json={**cfg, **changes}).raise_for_status()


def test_tenth_and_manual(client, monkeypatch):
    for i in range(9):
        create(client, str(i))
    t = create(client)
    assert client.get("/api/summaries").json() == []
    client.post(
        f"/api/turns/{t['id']}/edit", json={"output_text": "第十轮修改后的正文"}
    ).raise_for_status()
    next_turn = client.post("/api/turns", json={"outline": "下一轮"}).json()
    assert client.get("/api/summaries").json() == []
    started, release = Event(), Event()
    summarize = providers.summarize
    generate = providers.generate

    def slow_summary(cfg, task):
        started.set()
        assert release.wait(5)
        return summarize(cfg, task)

    def generate_while_summary_runs(cfg, task):
        assert started.wait(5)
        return generate(cfg, task)

    monkeypatch.setattr(providers, "summarize", slow_summary)
    monkeypatch.setattr(providers, "generate", generate_while_summary_runs)
    try:
        client.post(f"/api/turns/{next_turn['id']}/generate", json={}).raise_for_status()
        assert started.wait(5)
        assert client.get("/api/summaries/status").json()["auto_running"]
        assert client.get("/api/summaries").json() == []
    finally:
        release.set()
    assert not history.auto_jobs[workspace()].result(timeout=5).warning
    monkeypatch.setattr(providers, "summarize", summarize)
    cp = client.get("/api/summaries").json()[0]
    assert cp["start_sequence"] == 1 and cp["covered_through_sequence"] == 10
    assert cp["covered_through_turn_id"] == t["id"]
    assert "第十轮修改后的正文" in cp["summary_content"]
    assert client.post("/api/summaries/generate").json()["start_sequence"] == 11
    assert client.post("/api/summaries/generate").status_code == 409


def test_resume_and_failure(client, monkeypatch):
    options(client, auto_summary=False, summary_interval=2)
    t = create(client)
    client.post("/api/summaries/generate").raise_for_status()
    create(client)
    create(client)
    assert client.get("/api/summaries/status").json()["covered_through_sequence"] == t["sequence"]

    def fail(*args):
        raise HTTPException(502, "失败")

    monkeypatch.setattr(providers, "summarize", fail)
    options(client, auto_summary=True)
    assert client.get("/api/summaries/status").json()["pending"] == 2
    t = create(client)
    assert t["status"] == "active"
    assert history.auto_jobs[workspace()].result(timeout=5).warning
    assert "失败" in client.get("/api/summaries/status").json()["auto_warning"]
    assert client.post("/api/summaries/generate").status_code == 502
    assert client.get("/api/summaries/status").json()["pending"] == 3
    monkeypatch.setattr(providers, "summarize", lambda cfg, task: providers.SummaryResult(task))
    result = client.post("/api/summaries/generate").json()
    assert result["start_sequence"] == 2 and result["covered_through_sequence"] == 4


def test_auto_summary_discards_changed_source(client, monkeypatch):
    options(client, summary_interval=1)
    first = create(client)
    release = Event()

    def slow_summary(cfg, task):
        assert release.wait(5)
        return providers.SummaryResult(task)

    monkeypatch.setattr(providers, "summarize", slow_summary)
    try:
        create(client)
        client.post(
            f"/api/turns/{first['id']}/edit", json={"output_text": "修改后的第一轮"}
        ).raise_for_status()
    finally:
        release.set()
    assert "正文版本已变更" in history.auto_jobs[workspace()].result(timeout=5).warning
    assert client.get("/api/summaries").json() == []


def test_rollback_branch_and_old_selection(client):
    first = create(client, "第一幕")
    second = create(client, "第二幕")
    client.post("/api/summaries/generate").raise_for_status()
    old = create(client, "归档标记")
    client.post("/api/summaries/generate").raise_for_status()
    client.post("/api/history/rollback", json={"turn_id": second["id"]}).raise_for_status()
    assert client.get("/api/summaries/status").json()["covered_through_sequence"] == 2
    assert client.get("/api/turns/" + old["id"]).json()["status"] == "archived"
    new = create(client, "新时间线")
    assert new["sequence"] == 3 and new["id"] != old["id"]
    assert "归档标记" not in new["versions"][0]["context_snapshot"]
    client.post("/api/history/rollback", json={"turn_id": first["id"]}).raise_for_status()
    assert client.get("/api/summaries/status").json()["covered_through_sequence"] == 0
    assert all(c["status"] == "stale" for c in client.get("/api/summaries").json())
    base = "/api/turns/" + first["id"]
    client.post(base + "/edit", json={"output_text": "手动定稿"}).raise_for_status()
    cp = client.post("/api/summaries/generate").json()
    assert (
        "手动定稿" in cp["summary_content"]
        and first["versions"][0]["output_text"] not in cp["summary_content"]
    )
    client.post(
        base + "/select-version", json={"generation_id": first["selected_generation_id"]}
    ).raise_for_status()
    assert client.get("/api/summaries/" + cp["id"]).json()["status"] == "stale"


def test_projects_isolated(client):
    t = create(client)
    client.post("/api/projects", json={"id": "other", "name": "另一部小说"}).raise_for_status()
    assert client.get("/api/history?project_id=other").json() == []
    assert client.get("/api/turns/" + t["id"] + "?project_id=other").status_code == 404


def test_summary_input_budget_and_actual_usage(client, monkeypatch):
    options(client, auto_summary=False, summary_input_budget=500)
    first = create(client, "甲" * 100)
    second = create(client, "乙" * 100)
    tasks = []

    def summarize(_, task):
        tasks.append(task)
        return providers.SummaryResult("- [事件] 线索", 510, 25, 535, 10)

    monkeypatch.setattr(providers, "summarize", summarize)
    status = client.get("/api/summaries/status").json()
    assert not tasks
    assert status["pending"] == 2
    assert status["pending_input"]["estimated_input_tokens"] > 500
    assert status["next_batch"]["turn_count"] == 1
    cp = client.post("/api/summaries/generate").raise_for_status().json()
    assert cp["covered_through_turn_id"] == first["id"]
    stats = cp["input_report"]
    assert all(stats[k] == v for k, v in status["next_batch"].items())
    assert stats["source_text_characters"] == len(first["versions"][0]["output_text"])
    assert stats["estimated_input_tokens"] == providers.estimate_request(tasks[0])
    assert [stats[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens", "reasoning_tokens")] == [
        510, 25, 535, 10
    ]
    assert "乙" not in tasks[0]
    base = "/api/turns/" + second["id"]
    client.post(base + "/edit", json={"output_text": "乙" * 600}).raise_for_status()
    status = client.get("/api/summaries/status").json()
    assert status["pending"] == 1 and status["next_batch"] is None
    response = client.post("/api/summaries/generate")
    assert response.status_code == 422 and "第 2 轮" in response.json()["detail"]
    assert len(tasks) == 1


def test_regenerate_preserves_progress_and_replaces_only_on_success(client, monkeypatch):
    create(client, "第一段线索")
    first = client.post("/api/summaries/generate").json()
    create(client, "后续线索")
    second = client.post("/api/summaries/generate").json()
    draft = "/api/memory/files/" + first["draft_file"]
    content = client.get(draft).json()["content"]
    promoted = "/api/memory/files/memory/summaries/first.md"
    client.put(promoted, json={"content": content}).raise_for_status()
    endpoint = "/api/summaries/" + first["id"] + "/regenerate"

    def fail(*_):
        raise HTTPException(502, "总结请求失败")

    monkeypatch.setattr(providers, "summarize", fail)
    assert client.post(endpoint).status_code == 502
    assert not client.get(promoted).json()["notice"]
    assert len(client.get("/api/summaries").json()) == 2

    def summarize(_, task):
        assert "第一段线索" in task and "后续线索" not in task
        return providers.SummaryResult("- [事件] 新版")

    monkeypatch.setattr(providers, "summarize", summarize)
    new = client.post(endpoint).json()
    assert new["id"] != first["id"] and new["source_versions"] == first["source_versions"]
    assert new["summary_content"] == "- [事件] 新版"
    assert client.get(draft).json()["content"] == content
    assert "退出" in client.get(promoted).json()["notice"]
    assert client.get("/api/summaries/" + first["id"]).json()["status"] == "superseded"
    assert client.get("/api/summaries/" + second["id"]).json()["status"] == "valid"
    status = client.get("/api/summaries/status").json()
    assert status["covered_through_sequence"] == 2 and status["pending"] == 0
    assert client.post(endpoint).status_code == 409
