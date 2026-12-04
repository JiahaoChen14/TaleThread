import json
from pathlib import Path
from zipfile import ZipFile

from app.backup import backup
from app.config import config
from test_writing import create


def test_disused_memory_and_stale_tab(client, monkeypatch):
    from app import rag

    monkeypatch.setattr(rag, "encode", lambda texts, *_: [[1.0, 0.0] for t in texts])
    first = create(client)
    second = create(client)
    url = "/api/memory/files/memory/characters/夏柔.md"
    client.put(url, json={"content": "已遗失钥匙"}).raise_for_status()
    client.post("/api/rag/rebuild").raise_for_status()
    client.post("/api/history/rollback", json={"turn_id": first["id"]}).raise_for_status()
    assert client.post("/api/rag/search", json={"query": "钥匙"}).json() == []
    assert "已遗失钥匙" not in create(client)["versions"][0]["context_snapshot"]
    assert client.get(url).json()["content"] == "已遗失钥匙"
    assert (
        client.post(
            "/api/turns/" + first["id"] + "/edit",
            json={
                "output_text": "过时的页面",
                "expected_generation_id": second["selected_generation_id"],
            },
        ).status_code
        == 409
    )


def test_keys_validation_and_backup(client, tmp_path):
    cfg = client.get("/api/settings").json()
    for key in ("generation_configured", "summary_configured", "feedback_configured", "warning"):
        del cfg[key]
    # A disposable marker verifies output redaction. No credential is required.
    marker = "test-redaction-marker"
    r = client.put("/api/settings", json={**cfg, "generation_api_key": marker})
    assert marker not in r.text and r.json()["generation_configured"]
    assert (
        marker
        not in client.put(
            "/api/settings", json={**cfg, "token_budget": 0, "generation_api_key": marker}
        ).text
    )
    assert client.put("/api/settings", json={**cfg, "generation_api_key": ""}).json()["generation_configured"]
    t = create(client)
    archive = backup(config().projects, tmp_path / "backups")
    with ZipFile(archive) as z:
        assert z.testzip() is None and not any(".env" in name for name in z.namelist())
        z.extractall(tmp_path / "restored")
    import sqlite3

    with sqlite3.connect(tmp_path / "restored/projects/default/database/novel.db") as db:
        assert (
            db.execute("SELECT selected_generation_id FROM turns").fetchone()[0]
            == t["selected_generation_id"]
        )
