import json
import pytest
from app import rag
from test_writing import create


def save(c, key, data):
    url = "/api/memory/files/" + key
    current = c.get(url)
    return c.put(
        url, json={"content": data, "expected_hash": current.json().get("fingerprint", "")}
    )


@pytest.fixture
def embeddings(monkeypatch):
    def encode(texts, *_):
        return [[1.0, float("灯塔" in t), float("夏柔" in t)] for t in texts]

    monkeypatch.setattr(rag, "encode", encode)


def test_real_chroma_atomic_switch(client, embeddings, monkeypatch):
    key = "memory/events/海岸.md"
    save(client, key, "## 重逢\n夏柔来到灯塔\n\n## 分别\n船驶出港口").raise_for_status()
    save(client, "memory/drafts/废案.md", "秘密废案").raise_for_status()
    s = client.post("/api/rag/rebuild").json()
    assert s["documents"] == 1 and s["chunks"] == 2, s

    def query():
        return client.post(
            "/api/rag/search", json={"query": "灯塔", "document_type": "events"}
        ).json()

    assert query()[0]["source_file"] == key
    t = create(client, "夏柔去灯塔")
    assert key in json.loads(t["versions"][0]["context_snapshot"])["检索记忆"]
    with monkeypatch.context() as m:

        def fail(*_):
            raise RuntimeError()

        m.setattr(rag, "encode", fail)
        assert client.post("/api/rag/rebuild").status_code == 503
    assert client.get("/api/rag/status").json() == s and query()
    save(client, key, "新事件").raise_for_status()
    assert query() == []
    assert client.post("/api/rag/rebuild").json()["collection"] != s["collection"]
    assert query()[0]["text"] == "新事件"


def test_stale_source_excluded(client, embeddings):
    t = create(client)
    create(client)
    cp = client.post("/api/summaries/generate").json()
    key = "memory/summaries/记录.md"
    draft = client.get("/api/memory/files/" + cp["draft_file"]).json()
    save(client, key, draft["content"]).raise_for_status()
    client.post("/api/rag/rebuild").raise_for_status()
    req = {"query": "记录"}
    assert client.post("/api/rag/search", json=req).json()
    client.post("/api/history/rollback", json={"turn_id": t["id"]}).raise_for_status()
    assert client.post("/api/rag/search", json=req).json() == []
    assert client.get("/api/memory/files/" + key).is_success


def test_files_and_context(client):
    key = "memory/characters/夏柔.yaml"
    save(client, key, "name: 夏柔\nkeywords: [夏柔]\n状态: 受伤").raise_for_status()
    t = create(client)
    assert "受伤" in t["versions"][0]["context_snapshot"]
    assert (
        client.put(
            "/api/memory/files/" + key, json={"content": "内容", "expected_hash": "old"}
        ).status_code
        == 409
    )
    assert save(client, "database/novel.md", "wrong").status_code == 400
    assert save(client, "memory/events/C:bad.md", "wrong").status_code == 400
    assert client.delete("/api/memory/files/" + key).is_success
    assert client.get("/api/memory/files/" + key).status_code == 404
