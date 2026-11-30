import json

from fastapi import HTTPException
from app import manuscript, providers


def create(c, outline="夏柔进门", pid="default"):
    t = c.post("/api/turns", params={"project_id": pid}, json={"outline": outline}).json()
    r = c.post(f"/api/turns/{t['id']}/generate", params={"project_id": pid}, json={})
    assert r.status_code == 200, r.text
    return r.json()


def test_manuscript_uses_latest_saved_version_of_each_active_turn(client, tmp_path):
    path = tmp_path / "projects" / "default" / "manuscript.txt"
    first = create(client)
    create(client, "旧时间线")
    client.post("/api/history/rollback", json={"turn_id": first["id"]}).raise_for_status()
    assert path.read_bytes().decode("utf-8") == first["versions"][0]["output_text"]
    second = create(client, "新时间线")
    client.post("/api/turns", json={"outline": "还没生成"}).raise_for_status()

    first_url = f"/api/turns/{first['id']}"
    latest = "第一轮新版\n保留换行"
    client.post(f"{first_url}/edit", json={"output_text": latest}).raise_for_status()
    client.post(
        f"{first_url}/select-version", json={"generation_id": first["selected_generation_id"]}
    ).raise_for_status()

    expected = latest + "\n\n" + second["versions"][0]["output_text"]
    assert path.read_bytes() == expected.encode("utf-8")
    mtime = path.stat().st_mtime_ns
    assert client.get("/api/manuscript").raise_for_status().json() == {"text": expected, "turn_count": 2}
    download = client.get("/api/manuscript/download").raise_for_status()
    assert download.content == path.read_bytes()
    assert download.headers["content-disposition"] == 'attachment; filename="default-manuscript.txt"'
    assert path.stat().st_mtime_ns == mtime
    client.post("/api/projects", json={"id": "other", "name": "另一部小说"}).raise_for_status()
    assert client.get("/api/manuscript?project_id=other").json() == {"text": "", "turn_count": 0}


def test_manuscript_recovers_after_failed_sync_and_rebuilds_missing_copy(client, tmp_path, monkeypatch):
    turn = create(client)
    path = tmp_path / "projects" / "default" / "manuscript.txt"
    previous = path.read_bytes()
    text = "长篇正文。" * 200_000

    def blocked(*args):
        raise PermissionError("file in use")

    with monkeypatch.context() as patch:
        patch.setattr(manuscript, "write_file", blocked)
        result = client.post(f"/api/turns/{turn['id']}/edit", json={"output_text": text})
        assert "TXT 同步失败" in result.raise_for_status().json()["warning"]
        assert path.read_bytes() == previous
        assert client.get("/api/manuscript").status_code == 503

    expected = text.encode("utf-8")
    assert client.get("/api/manuscript/download").raise_for_status().content == expected
    assert path.read_bytes() == expected
    path.unlink()
    assert client.get("/api/manuscript").raise_for_status().json() == {"text": text, "turn_count": 1}
    assert path.read_bytes() == expected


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


def test_generation_prompt_selection_changes_only_new_version(client, monkeypatch):
    path = "prompts/自定义/悬疑.md"
    content = "让线索分段出现。\n"
    client.put(f"/api/memory/files/{path}", json={"content": content}).raise_for_status()
    available = {
        item["path"]: item for item in client.get("/api/generation-prompts").raise_for_status().json()
    }
    assert available[path] == {"path": path, "selected": False}
    assert available["prompts/system.md"]["selected"]
    assert not available["prompts/rewrite.md"]["selected"]
    assert not available["prompts/summary.md"]["selected"]
    first = create(client)
    original = first["versions"][0]
    original_snapshot = json.loads(original["context_snapshot"])
    assert {"生成任务", "系统写作规则", "写作风格"} <= original_snapshot.keys()

    tasks = []

    def generate(cfg, task):
        tasks.append(task)
        return providers.GenerationResult("新版正文")

    monkeypatch.setattr(providers, "generate", generate)
    url = f"/api/turns/{first['id']}/generate"
    assert client.post(url, json={"prompt_files": ["worldbook/其他.md"]}).status_code == 422
    assert client.post(url, json={"prompt_files": ["prompts/../其他.md"]}).status_code == 400
    updated = client.post(url, json={
        "prompt_files": [path],
    }).raise_for_status().json()
    assert len(tasks) == 1
    assert f"【提示词 · 自定义/悬疑.md】\n{content}" in tasks[0]
    assert "【系统写作规则】" not in tasks[0]
    assert "【当前粗纲】\n夏柔进门" in tasks[0]
    older, newer = updated["versions"]
    assert older == original
    snapshot = json.loads(newer["context_snapshot"])
    assert snapshot["提示词 · 自定义/悬疑.md"] == content
    assert not {"生成任务", "系统写作规则", "写作风格"} & snapshot.keys()
    sources = {item["source"] for item in newer["context_report"]["selected"]}
    assert {source for source in sources if source.startswith("prompts/")} == {path}

    empty = client.post(url, json={"prompt_files": []}).raise_for_status().json()
    assert not any(item["source"].startswith("prompts/") for item in empty["versions"][-1]["context_report"]["selected"])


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
