import hashlib
import json
from pathlib import PurePosixPath
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, delete, func

from .api import ProjectPath
from .files import parse, read
from .character_state import apply, replay, sync, value_of
from .storage import (AttributeChange, AttributeDefinition, CharacterProfile, Generation,
                      InitialAttribute, Turn, require, transaction)

router = APIRouter(prefix="/api/characters")


class Definition(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=2000)
    enabled: bool = True
    sort_order: int = Field(0, ge=-2147483648, le=2147483647)


class Value(BaseModel):
    value: object


class Operation(Value):
    operation: Literal["DIRECT", "SET", "DELTA", "MULTIPLY", "DIVIDE", "SUBTRACT"]


@router.get("")
def catalogue(root: ProjectPath):
    with transaction(root) as db:
        sync(db, root)
        profiles = []
        for profile in db.scalars(select(CharacterProfile).order_by(CharacterProfile.archived, CharacterProfile.path)):
            name = PurePosixPath(profile.path).stem
            if not profile.archived:
                try:
                    metadata, _ = parse(profile.path, read(root, profile.path))
                except HTTPException:
                    continue
                if isinstance(metadata.get("name"), str):
                    name = metadata["name"] or name
            profiles.append(dict(id=profile.id, name=name, path=profile.path, archived=profile.archived))
        return dict(definitions=list(db.scalars(select(AttributeDefinition).order_by(
            AttributeDefinition.sort_order, AttributeDefinition.name))),
            profiles=profiles,
            sequence=db.scalar(select(func.max(Turn.sequence)).where(Turn.status == "active")) or 0)


@router.post("/definitions")
@router.put("/definitions/{identifier}")
def definition(item: Definition, root: ProjectPath, identifier: str = ""):
    with transaction(root) as db:
        name = item.name.strip()
        if not name:
            raise HTTPException(422, "请输入属性名")
        other = db.scalar(select(AttributeDefinition.id).where(AttributeDefinition.name == name))
        if other and other != identifier:
            raise HTTPException(409, "属性名重复")
        row = require(db, AttributeDefinition, identifier) if identifier else AttributeDefinition()
        for key, value in item.model_dump().items():
            setattr(row, key, name if key == "name" else value)
        db.add(row)
        db.flush()
        return row


@router.delete("/definitions/{identifier}")
def remove(identifier: str, root: ProjectPath):
    with transaction(root) as db:
        row = require(db, AttributeDefinition, identifier)
        if any(db.scalar(select(m.attribute_id).where(m.attribute_id == identifier).limit(1))
               for m in (AttributeChange, InitialAttribute)):
            raise HTTPException(409, "属性已有记录，可将其停用")
        db.delete(row)


class Relink(BaseModel):
    replacement_id: str


@router.put("/{cid}/relink")
def relink(cid: str, item: Relink, root: ProjectPath):
    with transaction(root) as db:
        sync(db, root)
        history = require(db, CharacterProfile, cid)
        target = require(db, CharacterProfile, item.replacement_id)
        if not history.archived or target.archived:
            raise HTTPException(409, "请将归档人物关联到现有人物文件")
        if any(db.scalar(select(model.character_id).where(model.character_id == target.id).limit(1))
               for model in (InitialAttribute, AttributeChange)):
            raise HTTPException(409, "目标人物已有属性数据")
        # Preserve the target ID for immutable generation snapshots.
        target.archived = True
        db.flush()
        history.path, history.file_key, history.archived = target.path, target.file_key, False


@router.get("/{cid}/history")
def history(cid: str, root: ProjectPath, through: int | None = None, inactive: bool = False,
            attribute_id: str | None = None):
    with transaction(root) as db:
        require(db, CharacterProfile, cid)
        values, rows = replay(db, [cid], through, inactive)
        return dict(values={a: v for (_, a), v in values.items()},
                    history=[r for r in rows if not attribute_id or r["attribute_id"] == attribute_id])


@router.put("/{cid}/initial/{aid}")
def initial(cid: str, aid: str, item: Value, root: ProjectPath):
    with transaction(root) as db:
        sync(db, root)
        if require(db, CharacterProfile, cid).archived:
            raise HTTPException(409, "人物已归档")
        require(db, AttributeDefinition, aid)
        row = db.get(InitialAttribute, (cid, aid))
        if item.value is None:
            if row:
                db.delete(row)
        else:
            db.merge(InitialAttribute(character_id=cid, attribute_id=aid, value=value_of(item.value)))


def saved_operations(db, cid, gid, aid):
    scope = (AttributeChange.character_id == cid, AttributeChange.generation_id == gid,
             AttributeChange.attribute_id == aid)
    rows = db.scalars(select(AttributeChange).where(*scope).order_by(AttributeChange.operation_order))
    return scope, [(row.operation, row.value) for row in rows]


def edit_revision(before, operations):
    return hashlib.sha256(json.dumps([before, operations], ensure_ascii=False).encode()).hexdigest()


@router.get("/{cid}/versions/{gid}/{aid}")
def version_state(cid: str, gid: str, aid: str, root: ProjectPath):
    with transaction(root) as db:
        require(db, CharacterProfile, cid)
        require(db, AttributeDefinition, aid)
        gen = require(db, Generation, gid)
        turn = require(db, Turn, gen.turn_id)
        _, ops = saved_operations(db, cid, gid, aid)
        active = turn.status == "active" and turn.selected_generation_id == gid
        before = None
        if active:
            values, _ = replay(db, [cid], turn.sequence - 1)
            before = values.get((cid, aid))
        return dict(active=active, before=before, operations=[dict(operation=k, value=v) for k,v in ops],
                    revision=edit_revision(before, ops))


@router.put("/{cid}/versions/{gid}/{aid}")
def save(cid: str, gid: str, aid: str, items: list[Operation], root: ProjectPath,
         expected_revision: str | None = None):
    with transaction(root) as db:
        sync(db, root)
        gen = require(db, Generation, gid)
        turn = require(db, Turn, gen.turn_id)
        if turn.status != "active" or turn.selected_generation_id != gid:
            raise HTTPException(409, "正文版本已失效，请刷新")
        if require(db, CharacterProfile, cid).archived or not require(db, AttributeDefinition, aid).enabled:
            raise HTTPException(409, "人物或属性已停用")
        values, _ = replay(db, [cid], turn.sequence - 1)
        before = values.get((cid, aid))
        scope, old = saved_operations(db, cid, gid, aid)
        if expected_revision is not None and expected_revision != edit_revision(before, old):
            raise HTTPException(409, "属性操作或前置状态已改变，请重新载入后再编辑")
        db.execute(delete(AttributeChange).where(*scope))
        order = 0
        for item in items:
            value = value_of(item.value)
            op = item.operation
            if op == "DIRECT":
                if before == value:
                    continue
                if isinstance(before, (float, int)) and isinstance(value, float):
                    op, value = "DELTA", value_of(value - before)
                else:
                    op = "SET"
            if op != "SET" and not isinstance(value, float):
                raise HTTPException(422, "运算参数必须为数字")
            if op == "DIVIDE":
                if value == 0:
                    raise HTTPException(422, "除数不能为零")
                op, value = "MULTIPLY", value_of(1 / value)
            elif op == "SUBTRACT":
                op, value = "DELTA", -value
            before, warning = apply(before, op, value)
            if warning and (op, value) not in old:
                raise HTTPException(422, warning)
            if (op, value) in old:
                old.remove((op, value))
            db.add(AttributeChange(character_id=cid, generation_id=gid, turn_id=turn.id,
                                   attribute_id=aid, operation_order=order, operation=op, value=value))
            order += 1
