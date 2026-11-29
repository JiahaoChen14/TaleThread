from fastapi import HTTPException
from app import providers


def create(c, outline="夏柔进门", pid="default"):
    t = c.post("/api/turns", params={"project_id": pid}, json={"outline": outline}).json()
    r = c.post(f"/api/turns/{t['id']}/generate", params={"project_id": pid}, json={})
    assert r.status_code == 200, r.text
    return r.json()


def test_manuscript_uses_latest_saved_version_of_each_active_turn(client):
    first = create(client)
    create(client, "旧时间线")
    client.post("/api/history/rollback", json={"turn_id": first["id"]}).raise_for_status()
    second = create(client, "新时间线")
    client.post("/api/turns", json={"outline": "还没生成"}).raise_for_status()

    first_url = f"/api/turns/{first['id']}"
    latest = "第一轮新版\n保留换行"
    client.post(f"{first_url}/edit", json={"output_text": latest}).raise_for_status()
    client.post(
        f"{first_url}/select-version", json={"generation_id": first["selected_generation_id"]}
    ).raise_for_status()

    result = client.get("/api/manuscript").raise_for_status().json()
    assert result == {"text": latest + "\n\n" + second["versions"][0]["output_text"], "turn_count": 2}
    client.post("/api/projects", json={"id": "other", "name": "另一部小说"}).raise_for_status()
    assert client.get("/api/manuscript?project_id=other").json() == {"text": "", "turn_count": 0}


def test_archive_pending_turn_with_same_sequence_as_active_turn(client):
    pending = client.post("/api/turns", json={"outline": "待生成粗纲"}).raise_for_status().json()
    active = create(client)
    assert pending["sequence"] == active["sequence"]

    base = f"/api/turns/{pending['id']}"
    archived = client.post(f"{base}/archive").raise_for_status().json()
    assert archived == {**pending, "status": "archived"}
    assert client.post(f"{base}/archive").json() == archived
    assert client.post(f"{base}/generate", json={}).status_code == 409
    assert client.post(f"/api/turns/{active['id']}/archive").status_code == 409
    assert client.get(f"/api/turns/{active['id']}").json() == active
    assert archived in client.get("/api/history").json()


def test_rewrite_selected_and_snapshot(client, monkeypatch):
    t = create(client)
    base = "/api/turns/" + t["id"]
    first = t["versions"][0]
    tasks = []

    def model(cfg, task):
        tasks.append(task)
        return providers.GenerationResult(f"新正文{len(tasks)}")

    monkeypatch.setattr(providers, "generate", model)
    for _ in range(2):
        assert client.post(base + "/rewrite", json={"revision_prompt": "调整节奏"}).is_success
    assert first["output_text"] in tasks[0] and "新正文1" in tasks[1]
    client.post(base + "/select-version", json={"generation_id": first["id"]}).raise_for_status()
    v = client.post(base + "/rewrite", json={"revision_prompt": "调整节奏"}).json()["versions"]
    assert v[3]["parent_id"] == first["id"] and v[3]["context_snapshot"] == first["context_snapshot"]
    assert (
        first["outline"] in tasks[-1] and first["output_text"] in tasks[-1] and "调整节奏" in tasks[-1]
    )
    assert v[0] == first and len(client.get("/api/turns").json()) == 1
    updated = client.post(base + "/generate", json={"outline": "新大纲"}).json()
    assert updated["versions"][-1]["outline"] == "新大纲"
    assert (
        client.post(base + "/select-version", json={"generation_id": first["id"]}).json()["outline"]
        == first["outline"]
    )


def test_provider_failure_atomic(client, monkeypatch):
    t = create(client)

    def fail(*args):
        raise HTTPException(502, "测试失败")

    monkeypatch.setattr(providers, "generate", fail)
    base = "/api/turns/" + t["id"]
    assert client.post(base + "/rewrite", json={"revision_prompt": "重写"}).status_code == 502
    assert client.get(base).json() == t
    request = {"revision_prompt": "调整节奏", "draft_text": "手改后的正文。"}
    assert client.post(base + "/rewrite", json=request).status_code == 502
    assert client.get(base).json() == t

    def succeed(cfg, task):
        assert request["draft_text"] in task
        return providers.GenerationResult("重写结果")

    monkeypatch.setattr(providers, "generate", succeed)
    versions = client.post(base + "/rewrite", json=request).json()["versions"]
    assert versions[-2]["output_text"] == request["draft_text"]
    assert versions[-1]["parent_id"] == versions[-2]["id"]
