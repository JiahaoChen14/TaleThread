from fastapi import HTTPException
from app import providers
from test_writing import create


def options(c, **changes):
    cfg = c.get("/api/settings").json()
    for field in ("generation_configured", "summary_configured", "warning"):
        cfg.pop(field, None)
    c.put("/api/settings", json={**cfg, **changes}).raise_for_status()


def test_tenth_and_manual(client):
    for i in range(9):
        create(client, str(i))
    assert client.get("/api/summaries").json() == []
    t = create(client)
    cp = client.get("/api/summaries").json()[0]
    assert cp["start_sequence"] == 1 and cp["covered_through_sequence"] == 10
    assert cp["covered_through_turn_id"] == t["id"]
    create(client)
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
    t = create(client)
    assert t["warning"] and t["status"] == "active"
    assert client.post("/api/summaries/generate").status_code == 502
    assert client.get("/api/summaries/status").json()["pending"] == 3
    monkeypatch.setattr(providers, "summarize", lambda cfg, task: task)
    result = client.post("/api/summaries/generate").json()
    assert result["start_sequence"] == 2 and result["covered_through_sequence"] == 4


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
