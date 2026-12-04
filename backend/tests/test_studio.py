import json
import httpx
import pytest
from fastapi import HTTPException
from app import history, providers, rag
from app.config import config
from app.files import file_path, tree
from app.storage import workspace
from test_writing import create


def test_recursive_library_and_history_index(client, monkeypatch):
    vectors = []

    def encode(texts, *_):
        vectors.extend(texts)
        return [[1.0, float("阿柔" in text)] for text in texts]

    monkeypatch.setattr(rag, "encode", encode)
    folder = "memory/characters/main/cast"
    assert client.post("/api/memory/folders", json={"path": folder}).is_success
    card = "---\nname: 夏柔\naliases: [阿柔]\n---\n全卡结尾"
    fixtures = {
        folder + "/hero.md": card,
        "memory/characters/阿柔.md": "---\nname: 阿柔\n---\n不应加载的卡片",
        "worldbook/items/钥匙.yml": "keywords: [阿柔]\n物品: 铜钥匙",
        "memory/organizations/a.md": "公会",
        "memory/locations/a.md": "北港",
        "memory/world/rules/base.md": "世界规则",
        "memory/drafts/a.md": "草稿",
        "memory/events/day/visit.md": "---\ncharacters: [阿柔]\nlocations: [商场]\n---\n重返旧地",
        "memory/summaries/day/end.md": "归来",
    }
    for path, body in fixtures.items():
        client.put("/api/memory/files/" + path, json={"content": body}).raise_for_status()
    assert client.post("/api/rag/rebuild").json()["documents"] == 2
    assert any("阿柔" in v and "重返旧地" in v for v in vectors)
    result = client.post(
        "/api/rag/query", json={"query": "旧地", "entity": "阿柔", "document_type": "events"}
    ).json()
    assert result["embedded"] and result["candidates"] == len(result["hits"]) == 1
    hit = result["hits"][0]
    assert json.loads(hit["location_names"]) == ["商场"]
    snap = json.loads(create(client, "阿柔回来")["versions"][0]["context_snapshot"])
    assert card in snap["相关设定与状态"] and "铜钥匙" in snap["相关设定与状态"]
    assert "不应加载的卡片" not in snap["相关设定与状态"]
    assert "草稿" not in snap["检索记忆"] and card not in snap["检索记忆"]
    page = client.get("/api/rag/chunks", params={"chunk_id": hit["document_id"]}).json()
    assert page["items"][0]["dimension"] == len(page["items"][0]["vector"]) == 2
    assert any(v["field"] == "character_names" for v in client.get("/api/rag/metadata").json())
    client.post("/api/projects", json={"id": "other", "name": "另一本书"}).raise_for_status()
    assert client.get("/api/rag/chunks?project_id=other").json()["items"] == []
    url = "/api/memory/folders/" + folder
    client.patch(url, json={"path": folder + "2"}).raise_for_status()
    key = folder + "2/hero.md"
    assert client.get("/api/memory/files/" + key).json()["content"] == card
    assert client.delete(url + "2").status_code == 409
    assert client.delete("/api/memory/files/" + key).json()["path"].endswith("/" + key)
    assert client.delete(url + "2").is_success


def test_project_links_and_paths(client, tmp_path):
    root = workspace()
    for key in ("memory/events/../world/base.md", "C:/base.md", "/worldbook/base.md"):
        with pytest.raises(HTTPException):
            file_path(root, key)
    target = tmp_path / "outside"
    target.mkdir()
    link = root / "memory/events/link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        # Windows junctions are directory reparse points usable without symlink privilege.
        import subprocess

        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True
        )
    assert not any("events/link" in p for p, _ in tree(root))
    with pytest.raises(HTTPException):
        file_path(root, "memory/events/link/test.md")


def test_preview_and_incompatible_index(client, monkeypatch):
    key = "memory/events/day.md"
    client.put("/api/memory/files/" + key, json={"content": "abcdefgh"}).raise_for_status()
    prefs = {
        **client.get("/api/rag/settings").json(),
        "strategy": "fixed",
        "chunk_size": 4,
        "overlap": 2,
    }
    assert client.post("/api/rag/preview", json={"path": key, "settings": prefs}).json() == [
        "abcd",
        "cdef",
        "efgh",
    ]
    assert not client.get("/api/rag/status").json()["collection"]
    client.put("/api/rag/settings", json=prefs).raise_for_status()
    monkeypatch.setattr(rag, "encode", lambda texts, *_: [[1.0, 0.0] for t in texts])
    state = client.post("/api/rag/rebuild").json()
    assert state["chunks"] == 3 and state["dimension"] == 2
    monkeypatch.setattr(rag, "encode", lambda texts, *_: [[1.0] for t in texts])
    assert client.post("/api/rag/search", json={"query": "a"}).status_code == 409
    client.put("/api/rag/settings", json={**prefs, "overlap": 1}).raise_for_status()
    assert not client.get("/api/rag/status").json()["compatible"]
    assert client.post("/api/rag/query", json={"query": "a"}).status_code == 409
    assert list(rag.chunks(key, "a\n\nb", rag.RagSettings(strategy="paragraph", chunk_size=3))) == [
        "a",
        "b",
    ]
    assert list(rag.chunks(key, "# A\nx\n# B\ny", rag.RagSettings(strategy="heading"))) == [
        "# A\nx",
        "# B\ny",
    ]


def test_connection_probes(client, monkeypatch):
    cfg = config()

    def generate(body, task, capabilities):
        assert body.generation_model == "unsaved" and task == "只回复 OK"
        capabilities["top_k"] = False
        return "OK"

    monkeypatch.setattr(providers, "generate", generate)
    assert client.post(
        "/api/settings/test/generation",
        json={
            "generation_model": "unsaved",
            "generation_api_key": "test",
            "summary_base_url": "bad",
        },
    ).json()["capabilities"] == {"top_k": False}
    assert (
        client.post("/api/settings/test/summary", json={"summary_model": "local"}).json()["model"]
        == "local"
    )
    def analyze(body, task):
        assert body.feedback_model == "feedback-probe" and task == "只回复 OK"
        assert body.feedback_api_key.get_secret_value() == "temporary-feedback-key"
        assert body.feedback_protocol == "generate_content"
        assert body.summary_model == cfg.summary_model
        return providers.SummaryResult("OK")

    monkeypatch.setattr(providers, "analyze_feedback", analyze)
    response = client.post("/api/settings/test/feedback", json={
        "feedback_model": "feedback-probe", "feedback_protocol": "generate_content",
        "feedback_api_key": "temporary-feedback-key", "summary_model": "ignored",
    }).raise_for_status()
    assert response.json()["model"] == "feedback-probe"
    assert not client.get("/api/settings").json()["feedback_configured"]
    seen = []

    def post(url, json, timeout, trust_env):
        assert not trust_env
        seen.append((url, json))
        return httpx.Response(
            200,
            json={"embeddings": [[3.0, 4.0] for _ in json["input"]]},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx, "post", post)
    cfg.embedding_provider = "ollama"
    assert rag.embed(["甲", "乙"], cfg) == [[0.6, 0.8], [0.6, 0.8]]
    assert seen[0][0].endswith("/api/embed") and len(seen[0][1]["input"]) == 2
    r = client.post(
        "/api/settings/test/embedding",
        json={"embedding_provider": "ollama", "embedding_model": "test"},
    )
    assert r.json()["dimension"] == 2 and r.json()["model"] == "test"
    assert (
        client.get("/api/turns").json() == []
        and not client.get("/api/rag/status").json()["collection"]
    )
    assert client.get("/api/settings").json()["generation_model"] != "unsaved"


@pytest.mark.parametrize("outcome,status", [("missing", 404), ("offline", 503), ("malformed", 503)])
def test_ollama_failures(client, monkeypatch, outcome, status):
    def post(url, **kwargs):
        if outcome == "offline":
            raise httpx.ConnectError("connection refused")
        data = (
            {"error": "model missing Authorization: Bearer example-token"}
            if outcome == "missing"
            else {"embeddings": [[]]}
        )
        return httpx.Response(
            404 if outcome == "missing" else 200,
            json=data,
            headers={"x-request-id": "demo"},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx, "post", post)
    r = client.post("/api/settings/test/embedding", json={"embedding_provider": "ollama"})
    assert r.status_code == status and r.json()["debug_detail"]["provider"] == "ollama"
    if outcome == "missing":
        assert "model missing" in r.text and "example-token" not in r.text
        assert r.json()["debug_detail"]["request_id"] == "demo"


def test_candidate_limit_distance_and_model_change(client, monkeypatch):
    def encode(texts, *_):
        return [[1.0, float("远方" in text)] for text in texts]

    monkeypatch.setattr(rag, "encode", encode)
    for name in ("原地", "远方"):
        client.put(
            "/api/memory/files/memory/events/" + name + ".md",
            json={"content": "---\ncharacters: [主角]\n---\n" + name},
        ).raise_for_status()
    state = client.post("/api/rag/rebuild").json()
    prefs = client.get("/api/rag/settings").json()

    def settings(**fields):
        client.put("/api/rag/settings", json={**prefs, **fields}).raise_for_status()

    def query(**fields):
        return client.post("/api/rag/query", json={"query": "原地", **fields}).json()

    settings(top_k=1, candidate_k=1)
    assert query()["candidates"] == 1
    settings(top_k=2, candidate_k=2)
    hits = query()["hits"]
    assert len(hits) == 2 and hits[0]["distance"] < hits[1]["distance"]
    assert query(entity="主角", entity_field="locations")["hits"] == []
    assert len(query(entity="主角", entity_field="characters")["hits"]) == 2
    settings(top_k=1, candidate_k=2, max_distance=0.1)
    report = query()
    assert len(report["hits"]) == 1 and report["excluded"][0]["reason"] == "距离阈值"
    cfg = config()
    cfg.embedding_model = "different"
    monkeypatch.setattr(rag, "config", lambda: cfg)
    assert client.post("/api/rag/query", json={"query": "旧地"}).status_code == 409
    assert client.get("/api/rag/status").json()["collection"] == state["collection"]


def test_automatic_summary_warning_contains_transient_debug(client, monkeypatch):
    cfg = config().model_dump(mode="json")
    cfg.update(auto_summary=True, summary_interval=1, generation_api_key="", summary_api_key="")
    client.put("/api/settings", json=cfg).raise_for_status()

    def fail(*_):
        raise providers.ProviderError(
            429, "剧情总结", {"provider": "剧情总结", "message": "rate limit"}
        )

    monkeypatch.setattr(providers, "summarize", fail)
    assert not create(client)["warning"]
    turn = create(client)
    history.auto_jobs[workspace()].result(timeout=5)
    status = client.get("/api/summaries/status").json()
    assert status["auto_warning"] and status["auto_debug_detail"]["message"] == "rate limit"
    assert client.get("/api/turns/" + turn["id"]).json()["debug_detail"] is None
