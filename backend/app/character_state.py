"""Project-local character identity, ordered operations and timeline replay."""
import math
import os
import re

from fastapi import HTTPException
from sqlalchemy import select

from .files import files
from .storage import AttributeChange, AttributeDefinition, CharacterProfile, Generation, InitialAttribute, Turn

NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
PREFIX = "memory/characters/"


def value_of(raw):
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw or len(raw) > 500 or raw.lower().strip("+-") in {"inf", "infinity", "nan"}:
            raise HTTPException(422, "请输入有效的属性值（最多 500 字符）")
        if not NUMBER.fullmatch(raw):
            return raw
    elif type(raw) not in (int, float):
        raise HTTPException(422, "属性值必须为数字或文字")
    try:
        value = float(raw)
        if math.isfinite(value):
            return value
    except OverflowError:
        pass
    raise HTTPException(422, "数值必须有限")


def display(value):
    if isinstance(value, str):
        return value
    result = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if result == "-0" else result


def apply(before, operation, value):
    if operation == "SET":
        return value, ""
    if not isinstance(before, (int, float)):
        return before, "前置属性未配置或为文字，已跳过数值操作"
    result = before + value if operation == "DELTA" else before * value
    return (result, "") if math.isfinite(result) else (before, "计算溢出，已跳过操作")


def sync(db, root):
    from collections import Counter

    paths = {p: file_key(root / p) for p in files(root) if p.startswith(PREFIX)}
    active = list(db.scalars(select(CharacterProfile).where(~CharacterProfile.archived)))
    found = Counter(paths.values())
    known = Counter(p.file_key for p in active)
    moved = {}
    for profile in active:
        # A verified offline backup clears machine-specific keys in its copy.
        if profile.file_key == "" and profile.path in paths:
            profile.file_key = paths[profile.path]
        if paths.get(profile.path) == profile.file_key:
            del paths[profile.path]
            continue
        profile.archived = True
        if known[profile.file_key] == found[profile.file_key] == 1:
            moved[profile.file_key] = profile
    db.flush()
    for path, key in paths.items():
        profile = moved.get(key)
        if profile:
            profile.path, profile.archived = path, False
        else:
            db.add(CharacterProfile(path=path, file_key=key))
    db.flush()


def file_key(path):
    stat = path.stat()
    birth = getattr(stat, 'st_birthtime_ns', stat.st_ctime_ns if os.name == 'nt' else '')
    return f"{stat.st_dev}:{stat.st_ino}:{birth}"


def replay(db, ids, through=None, inactive=False):
    values = {}
    history = []
    for row in db.scalars(select(InitialAttribute).where(InitialAttribute.character_id.in_(ids))):
        values[row.character_id, row.attribute_id] = row.value
        history.append(dict(character_id=row.character_id, attribute_id=row.attribute_id,
                            sequence=0, version=None, operation="INITIAL", value=row.value,
                            before=None, after=row.value, warning="", status="active"))
    query = (select(AttributeChange, Turn, Generation)
             .join(Turn, Turn.id == AttributeChange.turn_id)
             .join(Generation, Generation.id == AttributeChange.generation_id)
             .where(AttributeChange.character_id.in_(ids), Generation.turn_id == Turn.id))
    if through is not None:
        query = query.where(Turn.sequence <= through)
    if not inactive:
        query = query.where(Turn.status == "active", Turn.selected_generation_id == Generation.id)
    for row, turn, gen in db.execute(query.order_by(Turn.sequence, Turn.id, Generation.version,
                                                      AttributeChange.operation_order, AttributeChange.attribute_id)):
        key = row.character_id, row.attribute_id
        status = "archived" if turn.status == "archived" else (
            "active" if turn.selected_generation_id == gen.id else "inactive")
        before = after = None
        warning = ""
        if status == "active":
            before = values.get(key)
            after, warning = apply(before, row.operation, row.value)
            values[key] = after
        history.append(dict(character_id=row.character_id, attribute_id=row.attribute_id,
                            sequence=turn.sequence, turn_id=turn.id, generation_id=gen.id,
                            version=gen.version, operation_order=row.operation_order,
                            operation=row.operation, value=row.value, before=before,
                            after=after, warning=warning, status=status))
    return values, history


def legacy_settings(db, root, snapshot, sources, created_at):
    """Only adopt old blocks if the entire static section can be verified."""
    from datetime import datetime
    from .files import SETTING_PREFIXES, read

    category = "相关设定与状态"
    text = snapshot.get(category, "")
    if not text:
        return []
    items = [dict(item) for item in sources if item["category"] == category]
    if not items:
        keys = re.findall(r"(?:^|\n\n)\[([^\n\]]+)\]\n", text)
        items = [dict(source=k, category=category, priority=1, required=True,
                      selected=True, reason="原始快照") for k in keys]
    items.sort(key=lambda item: item["source"])
    sync(db, root)
    profiles = list(db.scalars(select(CharacterProfile)))
    timestamp = datetime.fromisoformat(created_at).timestamp()
    for item in items:
        key = item["source"]
        if not key.startswith(SETTING_PREFIXES):
            return []
        try:
            item["static_text"] = f"[{key}]\n{read(root, key)}"
        except HTTPException:
            return []
        candidates = [p for p in profiles if p.path == key]
        if key.startswith(PREFIX) and len(candidates) == 1 and not candidates[0].archived:
            stat = (root / key).stat()
            created = getattr(stat, "st_birthtime", stat.st_ctime)
            if created <= timestamp:
                item["character_id"] = candidates[0].id
    if "\n\n".join(item["static_text"] for item in items) != text:
        return []
    return items


def sections(db, ids, through):
    values, _ = replay(db, ids, through)
    definitions = list(db.scalars(select(AttributeDefinition).where(AttributeDefinition.enabled)
                                  .order_by(AttributeDefinition.sort_order, AttributeDefinition.name)))
    result = {}
    for identifier in ids:
        lines = [f"{d.name}：{display(values[identifier, d.id])}" for d in definitions
                 if values.get((identifier, d.id)) is not None]
        result[identifier] = "\n\n## 当前人物属性\n" + "\n".join(lines) if lines else ""
    return result
