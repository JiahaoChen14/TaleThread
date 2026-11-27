import json
import pytest
from fastapi import HTTPException

from app import providers
from app.character_state import display, value_of
from test_writing import create

ROOT = "/api/characters"
PATH = "memory/characters/team/小春.md"
FILE = "/api/memory/files/" + PATH


def setup_character(c):
    c.put(FILE, json={"content": "---\naliases: [小春]\n---\n静态设定"}).raise_for_status()
    aid = c.post(ROOT + "/definitions", json={"name": "耐力"}).json()["id"]
    cid = c.get(ROOT).json()["profiles"][0]["id"]
    return ROOT + "/" + cid, aid


def operations(c, base, aid, turn, *pairs):
    return c.put(f"{base}/versions/{turn['selected_generation_id']}/{aid}",
                 json=[dict(operation=op, value=value) for op, value in pairs])


def test_replay_and_version_switch(client):
    c = client
    base, aid = setup_character(c)
    initial = f"{base}/initial/{aid}"
    c.put(initial, json={"value": 10}).raise_for_status()
    a, b, d = [create(c) for _ in range(3)]
    for _ in range(2):
        operations(c, base, aid, a, ("DIRECT", 15), ("MULTIPLY", 2)).raise_for_status()
    operations(c, base, aid, b, ("SUBTRACT", 4), ("DIVIDE", 2)).raise_for_status()
    operations(c, base, aid, d, ("SET", "未知")).raise_for_status()
    def history(**params):
        return c.get(base + "/history", params=params).json()
    assert history(through=2)["values"][aid] == 13
    c.put(initial, json={"value": 20}).raise_for_status()
    assert history(through=2)["values"][aid] == 23
    assert history()["values"][aid] == "未知"
    edited = c.post("/api/turns/"+a["id"]+"/edit", json={"output_text":"另一个版本"}).json()
    assert edited["selected_generation_id"] != a["selected_generation_id"]
    assert history(through=2)["values"][aid] == 8
    assert operations(c, base, aid, a).status_code == 409
    assert any(r["status"] == "inactive" for r in history(inactive=True)["history"])
    c.post("/api/turns/"+a["id"]+"/select-version",
           json={"generation_id":a["selected_generation_id"]}).raise_for_status()
    assert history(through=2)["values"][aid] == 23
    c.put(initial, json={"value": "???"}).raise_for_status()
    assert sum(bool(r["warning"]) for r in history()["history"]) == 4
    c.put(initial, json={"value": 10}).raise_for_status()
    assert not any(r["warning"] for r in history()["history"])
    assert operations(c, base, aid, b, ("SET", 5), ("DIVIDE", 0)).status_code == 422
    assert history(through=2)["values"][aid] == 13
    c.post("/api/history/rollback", json={"turn_id":a["id"]}).raise_for_status()
    assert create(c)["sequence"] == b["sequence"]
    assert history()["values"][aid] == 30
    assert operations(c, base, aid, b).status_code == 409
    assert any(r["status"] == "archived" for r in history(inactive=True)["history"])


def test_context_rewrite_and_identity(client, monkeypatch):
    c = client
    base, aid = setup_character(c)
    initial = f"{base}/initial/{aid}"
    c.put(initial, json={"value": .1 + .2}).raise_for_status()
    first = create(c, "小春出发")
    original = first["versions"][0]["context_snapshot"]
    assert "耐力：0.3" in original and "000000004" not in original
    assert "耐力" not in create(c, "空房间")["versions"][0]["context_snapshot"]
    operations(c, base, aid, first, ("SET", 999)).raise_for_status()
    c.put(initial, json={"value":"???"}).raise_for_status()
    c.put(FILE, json={"expected_hash":c.get(FILE).json()["fingerprint"], "content":"修改设定"}).raise_for_status()
    folder = "/api/memory/folders/memory/characters/team"
    c.patch(folder,json={"path":"memory/characters/小组"}).raise_for_status()
    path = "memory/characters/小组/小春.md"
    renamed = "memory/characters/小组/春.md"
    c.patch("/api/memory/files/"+path,json={"path":renamed}).raise_for_status()
    assert c.get(ROOT).json()["profiles"][0]["id"] == base.split("/")[-1]
    rewrite = "/api/turns/"+first["id"]+"/rewrite"
    result = c.post(rewrite,json={"revision_prompt":"精简"}).json()["versions"]
    snapshot = json.loads(result[-1]["context_snapshot"])["相关设定与状态"]
    assert snapshot.count("当前人物属性") == 1 and "耐力：???" in snapshot
    assert "静态设定" in snapshot and "修改设定" not in snapshot and "999" not in snapshot
    assert result[0]["context_snapshot"] == original
    operations(c, base, aid, {"selected_generation_id":result[-1]["id"]}, ("SET", 5)).raise_for_status()
    def fail(*args):
        raise HTTPException(502, "模拟失败")
    monkeypatch.setattr(providers, "generate", fail)
    assert c.post(rewrite,json={"revision_prompt":"精简"}).status_code == 502
    assert c.get(base+"/history").json()["values"][aid] == 5
    c.delete("/api/memory/files/"+renamed).raise_for_status()
    c.put("/api/memory/files/"+renamed,json={"content":"不同人物"}).raise_for_status()
    profiles = c.get(ROOT).json()["profiles"]
    assert len(profiles)==2
    new = next(p for p in profiles if not p["archived"])
    assert c.get(ROOT+"/"+new["id"]+"/history").json()["values"] == {}
    assert c.delete(ROOT+"/definitions/"+aid).status_code == 409


@pytest.mark.parametrize("raw", [True, None, [], "", "NaN", float("inf"), "1e500", "-Infinity"])
def test_invalid_value(raw):
    with pytest.raises(HTTPException):
        value_of(raw)


def test_catalogue_manual_context_and_conflict(client):
    c = client
    base, aid = setup_character(c)
    turn = create(c)
    url = f"{base}/versions/{turn['selected_generation_id']}/{aid}"
    revision = c.get(url).json()["revision"]
    assert c.put(url, json=[{"operation":"DELTA","value":1}]).status_code == 422
    c.put(url, params={"expected_revision":revision}, json=[{"operation":"DIRECT","value":"???"}]).raise_for_status()
    assert c.put(url, params={"expected_revision":revision}, json=[]).status_code == 409
    assert c.get(url).json()["operations"] == [{"operation":"SET","value":"???"}]
    c.put(ROOT+"/definitions/"+aid, json={"name":"耐久","enabled":True}).raise_for_status()
    def manual():
        t = c.post("/api/turns",json={"outline":"海边"}).json()
        return c.post("/api/turns/"+t["id"]+"/generate",json={"setting_files":[PATH]}).json()["versions"][0]
    v = manual()
    assert "耐久：???" in v["context_snapshot"]
    source = next(i for i in v["context_report"]["selected"] if i["source"] == PATH)
    assert source["character_id"] == base.split("/")[-1]
    c.put(ROOT+"/definitions/"+aid, json={"name":"耐久","enabled":False}).raise_for_status()
    assert "当前人物属性" not in manual()["context_snapshot"]
    assert c.get(base+"/history",params={"attribute_id":aid}).json()["values"][aid] == "???"
    assert c.get(base+"/history",params={"attribute_id":"other"}).json()["history"] == []
    c.post("/api/projects",json={"id":"second","name":"第二本"}).raise_for_status()
    assert c.get(ROOT,params={"project_id":"second"}).json()["definitions"] == []
    assert c.put(url,params={"project_id":"second"},json=[]).status_code == 404


def test_external_replacement_and_portable_backup(client, tmp_path):
    from zipfile import ZipFile
    from app.backup import backup
    from app.config import config
    from app.storage import transaction, workspace
    from app.character_state import sync
    from app.storage import CharacterProfile
    c = client
    base, aid = setup_character(c)
    cid = base.rsplit("/", 1)[-1]
    c.put(f"{base}/initial/{aid}",json={"value":-2.5}).raise_for_status()
    archive = backup(config().projects, tmp_path/"backup")
    with ZipFile(archive) as zipped:
        zipped.extractall(tmp_path/"restore")
    restored = tmp_path/"restore/projects/default"
    with transaction(restored) as db:
        sync(db, restored)
        assert not db.get(CharacterProfile,cid).archived
    path = workspace()/PATH
    path.rename(path.with_suffix(".old"))
    path.write_text("独立人物",encoding="utf-8")
    profiles = c.get(ROOT).json()["profiles"]
    replacement = next(p for p in profiles if not p["archived"])
    assert replacement["id"] != cid
    c.put(base+"/relink", json={"replacement_id":replacement["id"]}).raise_for_status()
    assert c.get(base+"/history").json()["values"][aid] == -2.5


def test_legacy_snapshot_and_order(client):
    from app.storage import Generation, transaction, workspace
    c = client
    base, aid = setup_character(c)
    t = create(c,"小春")
    url = "/api/turns/"+t["id"]+"/rewrite"
    with transaction(workspace()) as db:
        gen = db.get(Generation,t["selected_generation_id"])
        # Simulate a version created before source metadata existed.
        gen.context_report = None
    c.put(f"{base}/initial/{aid}",json={"value":10}).raise_for_status()
    first = c.post(url,json={"revision_prompt":"精简"}).json()
    assert "耐力：10" in first["versions"][-1]["context_snapshot"]
    operations(c,base,aid,first,("MULTIPLY",2),("DELTA",5)).raise_for_status()
    assert c.get(base+"/history").json()["values"][aid] == 25
    operations(c,base,aid,first,("DELTA",5),("MULTIPLY",2)).raise_for_status()
    assert c.get(base+"/history").json()["values"][aid] == 30
    assert operations(c,base,aid,first,("SET","无"),("MULTIPLY",2),("MULTIPLY",2)).status_code == 422
    second = c.post(url,json={"revision_prompt":"精简"}).json()["versions"][-1]
    assert second["context_snapshot"].count("当前人物属性") == 1
    assert c.get(base+"/history").json()["values"][aid] == 10


def test_set_recovery_and_overflow(client):
    base, aid = setup_character(client)
    steps = [create(client) for _ in range(4)]
    for turn, op, val in zip(steps, ["DIRECT","DIRECT","SET","MULTIPLY"], ["???",2,3,1e300]):
        operations(client,base,aid,turn,(op,val)).raise_for_status()
    rows = client.get(base+"/history").json()["history"]
    assert [row["operation"] for row in rows] == ["SET","SET","SET","MULTIPLY"]
    operations(client,base,aid,steps[2],("SET",1e300)).raise_for_status()
    row = client.get(base+"/history").json()["history"][-1]
    assert row["before"] == row["after"] == 1e300 and row["warning"]
    operations(client,base,aid,steps[2]).raise_for_status()
    row = client.get(base+"/history").json()["history"][-1]
    assert row["after"] == 2e300 and not row["warning"]


def test_old_project_upgrade_and_generation_boundary(client):
    import sqlite3
    from app.storage import workspace, engine
    c = client
    first = create(c)
    root = workspace()
    engine(root).dispose()
    engine.cache_clear()
    with sqlite3.connect(root/"database/novel.db") as old:
        for table in ("character_attribute_changes", "character_initial_attributes",
                      "character_profiles", "attribute_definitions"):
            old.execute(f"DROP TABLE {table}")
        old.execute("DROP INDEX generation_turn_pair")
    for _ in range(2):
        assert c.get(ROOT).json()["definitions"] == []
        assert c.get("/api/turns/"+first["id"]).json()["versions"] == first["versions"]
        engine(root).dispose()
        engine.cache_clear()
    base, aid = setup_character(c)
    c.put(f"{base}/initial/{aid}", json={"value":1}).raise_for_status()
    middle = create(c, "小春")
    operations(c,base,aid,middle,("DIRECT",2)).raise_for_status()
    later = create(c,"小春")
    operations(c,base,aid,later,("MULTIPLY",3)).raise_for_status()
    new = c.post("/api/turns/"+middle["id"]+"/generate",json={"outline":"小春重返故地"}).json()
    snapshot = new["versions"][-1]["context_snapshot"]
    assert "耐力：1" in snapshot and "耐力：6" not in snapshot
    assert c.get(base+"/history").json()["values"][aid] == 3
    assert c.get(f"{base}/versions/{new['selected_generation_id']}/{aid}").json()["operations"] == []
    assert c.get(f"{base}/versions/{middle['selected_generation_id']}/{aid}").json()["operations"] == [
        {"operation":"DELTA","value":1}]


def test_catalogue_discovers_nested_branches_on_next_read(client):
    paths = ["main/甲.md", "god/旧城/北区/乙.yaml", "god/新城/甲.yml"]
    for path in paths[:2]:
        client.put("/api/memory/files/memory/characters/" + path,
                   json={"content": "name: 角色"}).raise_for_status()
    def active_paths():
        return {p["path"] for p in client.get(ROOT).json()["profiles"] if not p["archived"]}
    assert active_paths() == {"memory/characters/" + path for path in paths[:2]}
    client.put("/api/memory/files/memory/characters/" + paths[2],
               json={"content": "name: 角色"}).raise_for_status()
    assert active_paths() == {"memory/characters/" + path for path in paths}


def test_display_precision():
    assert display(-.000000001) == "0"
    assert display(value_of("-.125")) == "-0.125"
