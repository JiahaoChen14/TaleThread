import json
import sqlite3
from zipfile import ZipFile

import pytest

from app import providers
from app.backup import backup
from app.config import config
from app.inventory_state import SOURCE, quantity_of, replay
from app.storage import ItemDefinition, engine, transaction, workspace
from fastapi import HTTPException
from test_writing import create

ROOT = "/api/inventory"


def item(client, name="饮用水", **fields):
    return client.post(ROOT + "/definitions", json={"name": name, **fields}).raise_for_status().json()


def version_url(turn, item_id):
    return f"{ROOT}/versions/{turn['selected_generation_id']}/{item_id}"


def save(client, turn, item_id, *operations, revision=None):
    url = version_url(turn, item_id)
    if revision is None:
        revision = client.get(url).raise_for_status().json()["revision"]
    return client.put(url, params={"expected_revision": revision}, json=[
        {"operation": operation, "value": value} for operation, value in operations
    ])


def state(client, item_id, **params):
    return client.get(ROOT, params=params).raise_for_status().json()["values"][item_id]


def test_upgrade_definitions_initial_and_project_isolation(client):
    existing = create(client)
    root = workspace()
    engine(root).dispose()
    engine.cache_clear()
    with sqlite3.connect(root / "database/novel.db") as old:
        for table in ("inventory_item_changes", "inventory_initial_items", "item_definitions"):
            old.execute(f"DROP TABLE {table}")
    for _ in range(2):
        assert client.get(ROOT).raise_for_status().json()["definitions"] == []
        assert client.get("/api/turns/" + existing["id"]).json()["versions"] == existing["versions"]
        engine(root).dispose()
        engine.cache_clear()

    water = item(client, " 饮用水 ")
    identifier = water["id"]
    assert water["name"] == "饮用水"
    assert client.post(ROOT + "/definitions", json={"name": "饮用水"}).status_code == 409
    path = ROOT + "/definitions/" + identifier
    assert client.put(path, json={"name": "纯净水", "sort_order": -2, "enabled": False}).json() == {
        "id": identifier, "name": "纯净水", "folder_path": "", "sort_order": -2, "enabled": False,
    }
    assert state(client, identifier) == {"quantity": 0, "description": ""}
    client.put(ROOT + "/initial/" + identifier,
               json={"quantity": 2.5, "description": " 007 "}).raise_for_status()
    catalogue = client.get(ROOT).json()
    assert catalogue["initial"][identifier] == catalogue["values"][identifier] == {
        "quantity": 2.5, "description": " 007 ",
    }
    assert catalogue["turn_id"] == existing["id"]
    assert client.delete(path).status_code == 409
    untouched = item(client, "杯子")
    client.delete(ROOT + "/definitions/" + untouched["id"]).raise_for_status()
    client.post("/api/projects", json={"id": "second", "name": "第二本"}).raise_for_status()
    assert client.get(ROOT, params={"project_id": "second"}).json()["definitions"] == []
    assert client.get(version_url(existing, identifier), params={"project_id": "second"}).status_code == 404


def test_folder_upgrade_and_move_preserve_item_history(client):
    aid = item(client)["id"]
    client.put(ROOT + "/initial/" + aid, json={"quantity": 1}).raise_for_status()
    turn = create(client)
    save(client, turn, aid, ("DELTA_QUANTITY", 2)).raise_for_status()
    root = workspace()
    engine(root).dispose()
    engine.cache_clear()
    with sqlite3.connect(root / "database/novel.db") as old:
        old.execute("ALTER TABLE item_definitions DROP COLUMN folder_path")
    assert client.get(ROOT).raise_for_status().json()["definitions"][0]["folder_path"] == ""

    url = ROOT + "/definitions/" + aid
    moved = client.put(url, json={"name": "饮用水", "folder_path": r" 补给 / 饮品\常温 "}).raise_for_status().json()
    assert moved["folder_path"] == "补给/饮品/常温" and moved["id"] == aid
    renamed = client.put(url, json={"name": "瓶装水"}).raise_for_status().json()
    assert renamed["folder_path"] == moved["folder_path"]
    for invalid in ("../补给", "补给//饮品", "/补给"):
        assert client.put(url, json={"name": "瓶装水", "folder_path": invalid}).status_code == 422
    assert state(client, aid)["quantity"] == 3
    assert client.get(version_url(turn, aid)).json()["operations"] == [{"operation": "DELTA_QUANTITY", "value": 2}]
    assert client.put(url, json={"name": "瓶装水", "folder_path": ""}).raise_for_status().json()["folder_path"] == ""


def test_replay_conflict_checkpoints_and_version_isolation(client):
    aid = item(client)["id"]
    init = ROOT + "/initial/" + aid
    client.put(init, json={"quantity": 0.3, "description": "瓶装"}).raise_for_status()
    a, b, c = [create(client) for _ in range(3)]
    save(client, a, aid, ("DELTA_QUANTITY", -0.1), ("SET_DESCRIPTION", "500"),
         ("SET_QUANTITY", 2.5), ("DELTA_QUANTITY", 0.5)).raise_for_status()
    assert state(client, aid, through=1) == {"quantity": 3, "description": "500"}
    save(client, b, aid, ("DELTA_QUANTITY", -2), ("SET_DESCRIPTION", "")).raise_for_status()
    save(client, c, aid, ("DELTA_QUANTITY", 1)).raise_for_status()
    assert state(client, aid) == {"quantity": 2, "description": ""}
    before_b = client.get(version_url(b, aid)).json()
    checkpoint = client.post("/api/summaries/generate").raise_for_status().json()
    changed = save(client, a, aid, ("SET_QUANTITY", 1)).raise_for_status().json()
    assert client.get("/api/summaries/" + checkpoint["id"]).json()["status"] == "stale"
    warning, = changed["warnings"]
    assert warning["turn_id"] == b["id"] and "负" in warning["warning"]
    assert warning["before"] == warning["after"] == {"quantity": 1, "description": "瓶装"}
    assert state(client, aid) == {"quantity": 2, "description": ""}
    assert client.get(ROOT).json()["warnings"] == [warning]
    assert save(client, b, aid, ("SET_QUANTITY", 9), revision=before_b["revision"]).status_code == 409
    assert save(client, b, aid, ("DELTA_QUANTITY", -2)).status_code == 422
    assert save(client, b, aid, ("SET_QUANTITY", -1)).status_code == 422
    assert save(client, b, aid, ("SET_DESCRIPTION", 5)).status_code == 422
    assert save(client, b, aid, ("SET_QUANTITY", True)).status_code == 422
    assert client.put(init, json={"quantity": -0.5}).status_code == 422
    assert client.put(version_url(b, aid), json=[]).status_code == 422

    url = "/api/turns/" + a["id"]
    edited = client.post(url + "/edit", json={"output_text": "手动定稿"}).raise_for_status().json()
    assert not client.get(version_url(edited, aid)).json()["operations"]
    assert save(client, a, aid).status_code == 409
    inactive, = client.get(ROOT + "/history", params={"status": "inactive", "turn_id": a["id"],
                                                    "item_id": aid}).json()["history"]
    assert inactive["before"]["quantity"] == 0.3 and inactive["after"]["quantity"] == 1
    client.post(url + "/select-version", json={"generation_id": a["selected_generation_id"]}).raise_for_status()
    assert state(client, aid, through=1)["quantity"] == 1
    client.post("/api/history/rollback", json={"turn_id": a["id"]}).raise_for_status()
    new = create(client)
    assert new["sequence"] == b["sequence"]
    save(client, new, aid, ("SET_QUANTITY", 8)).raise_for_status()
    archived = client.get(ROOT + "/history", params={"status": "archived", "turn_id": b["id"]}).json()["history"]
    assert len(archived) == 2 and archived[0]["before"]["quantity"] == 1
    assert state(client, aid)["quantity"] == 8
    assert save(client, b, aid).status_code == 409
    latest = client.get(version_url(new, aid)).json()
    client.delete(version_url(new, aid), params={"expected_revision": latest["revision"]}).raise_for_status()
    assert client.delete(version_url(new, aid), params={"expected_revision": latest["revision"]}).status_code == 409
    assert state(client, aid)["quantity"] == 1


@pytest.mark.parametrize("raw", [True, None, [], "", "0.5", float("inf"), float("nan"), 10**400])
def test_invalid_quantity(raw):
    with pytest.raises(HTTPException):
        quantity_of(raw)


def test_fractional_quantities_and_overflow(client):
    aid = item(client)["id"]
    turn = create(client)
    assert save(client, turn, aid, ("SET_QUANTITY", 1e308), ("DELTA_QUANTITY", 1e308)).status_code == 422
    url = version_url(turn, aid)
    revision = client.get(url).json()["revision"]
    assert client.put(url, params={"expected_revision": revision},
                      content='[{"operation":"SET_QUANTITY","value":1e999}]',
                      headers={"Content-Type": "application/json"}).status_code == 422
    save(client, turn, aid, ("SET_QUANTITY", 0.3), ("DELTA_QUANTITY", -0.1),
         ("DELTA_QUANTITY", -0.2)).raise_for_status()
    assert state(client, aid)["quantity"] == 0


def test_selected_context_rewrite_and_immutable_snapshot(client, monkeypatch):
    tasks = []

    def generate(_, task):
        tasks.append(task)
        return providers.GenerationResult("正文")

    monkeypatch.setattr(providers, "generate", generate)
    water = item(client)["id"]
    item(client, "零数量测试")
    disabled = item(client, "停用测试", enabled=False)["id"]
    client.put(ROOT + "/initial/" + disabled, json={"quantity": 1}).raise_for_status()
    client.put(ROOT + "/initial/" + water, json={"quantity": 3, "description": "500ml 瓶装"}).raise_for_status()
    path = "memory/characters/小春.md"
    client.put("/api/memory/files/" + path, json={"content": "静态人物设定"}).raise_for_status()
    first = create(client, "饮用水")
    assert "主角物品清单" not in tasks[-1]
    save(client, first, water, ("DELTA_QUANTITY", 5)).raise_for_status()
    second = create(client, "饮用水")
    url = "/api/turns/" + second["id"]
    save(client, second, water, ("SET_QUANTITY", 42)).raise_for_status()
    selected = client.post(url + "/generate", json={"setting_files": [SOURCE, path]}).raise_for_status().json()
    original = selected["versions"][-1]
    expected = "饮用水 × 8：500ml 瓶装"
    assert expected in tasks[-1] and expected in original["context_snapshot"]
    assert all(name not in tasks[-1] for name in ("零数量测试", "停用测试", "× 42"))
    source = next(x for x in original["context_report"]["selected"] if x["source"] == SOURCE)
    assert source["source_type"] == "dynamic_inventory" and source["priority"] == 1 and source["required"]
    assert not client.get(version_url(selected, water)).json()["operations"]
    assert client.post(url + "/generate", json={"setting_files": [SOURCE, "missing.md"]}).status_code == 422

    save(client, first, water, ("SET_QUANTITY", 10), ("SET_DESCRIPTION", "大瓶")).raise_for_status()
    rewritten = client.post(url + "/rewrite", json={
        "revision_prompt": "精简", "draft_text": "用户手稿",
    }).raise_for_status().json()
    now = rewritten["versions"][-1]
    assert "饮用水 × 10：大瓶" in tasks[-1] and expected not in tasks[-1]
    assert "静态人物设定" in now["context_snapshot"]
    assert rewritten["versions"][1] == original
    assert rewritten["versions"][2]["context_snapshot"] == original["context_snapshot"]
    assert any(x["source"] == SOURCE for x in now["context_report"]["snapshot_sources"])
    assert any(x["source"] == SOURCE for x in now["context_report"]["selected"])
    assert not client.get(version_url(rewritten, water)).json()["operations"]
    save(client, first, water, ("SET_QUANTITY", 0)).raise_for_status()
    again = client.post(url + "/rewrite", json={"revision_prompt": "再精简"}).raise_for_status().json()
    assert "当前没有已记录的持有物品" in tasks[-1]
    assert json.loads(again["versions"][-1]["context_snapshot"])["相关设定与状态"].count("主角物品清单") == 1
    old_url = "/api/turns/" + first["id"] + "/rewrite"
    client.post(old_url, json={"revision_prompt": "精简"}).raise_for_status()
    assert "主角物品清单" not in tasks[-1]


def test_selected_inventory_checks_required_token_budget(client, monkeypatch):
    tasks = []
    monkeypatch.setattr(providers, "generate", lambda _, task: tasks.append(task) or providers.GenerationResult("正文"))
    monkeypatch.setattr(providers, "count_tokens", lambda cfg, task: (
        cfg.token_budget + 1 if "[主角物品清单]" in task else 1, "estimate"
    ))
    turn = client.post("/api/turns", json={"outline": "出门"}).raise_for_status().json()
    url = "/api/turns/" + turn["id"] + "/generate"
    refused = client.post(url, json={"setting_files": [SOURCE]})
    assert refused.status_code == 422 and SOURCE in refused.json()["detail"]
    assert not tasks
    client.post(url, json={}).raise_for_status()
    assert len(tasks) == 1


def test_offline_backup_restores_inventory(client, tmp_path):
    aid = item(client, folder_path="补给/饮品")["id"]
    client.put(ROOT + "/initial/" + aid, json={"quantity": 1, "description": "瓶装"}).raise_for_status()
    turn = create(client)
    save(client, turn, aid, ("DELTA_QUANTITY", 2.5)).raise_for_status()
    archive = backup(config().projects, tmp_path / "backups")
    with ZipFile(archive) as zipped:
        zipped.extractall(tmp_path / "restore")
    with transaction(tmp_path / "restore/projects/default") as db:
        definition = db.get(ItemDefinition, aid)
        assert definition.name == "饮用水" and definition.folder_path == "补给/饮品"
        values, history = replay(db, history=True)
        assert values[aid] == {"quantity": 3.5, "description": "瓶装"}
        assert history[0]["before"]["quantity"] == 1
        assert history[0]["generation_id"] == turn["selected_generation_id"]
