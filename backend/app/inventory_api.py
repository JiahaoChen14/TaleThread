from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from .api import ProjectPath
from .character_api import edit_revision
from .inventory_state import EMPTY, apply, definitions, initial_states, quantity_of, replay
from .storage import Generation, InitialItem, ItemChange, ItemDefinition, Turn, require, transaction
from .writing import invalidate_checkpoints

router = APIRouter(prefix="/api/inventory")


class Definition(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    folder_path: str = Field("", max_length=500)
    sort_order: int = Field(0, ge=-2147483648, le=2147483647)
    enabled: bool = True


class Initial(BaseModel):
    quantity: object = 0
    description: str = ""


class Operation(BaseModel):
    operation: Literal["SET_QUANTITY", "DELTA_QUANTITY", "SET_DESCRIPTION"]
    value: object


def folder_path(raw):
    if not raw.strip():
        return ""
    parts = [part.strip() for part in raw.replace("\\", "/").split("/")]
    if any(not part or part in {".", ".."} or len(part) > 100
           or any(ord(char) < 32 for char in part) for part in parts):
        raise HTTPException(422, "请输入有效的目录路径，每级名称 1–100 字符，以 / 分隔")
    return "/".join(parts)


@router.get("")
def catalogue(root: ProjectPath, through: int | None = None):
    with transaction(root) as db:
        query = select(Turn).where(Turn.status == "active")
        if through is not None:
            query = query.where(Turn.sequence <= through)
        turn = db.scalar(query.order_by(Turn.sequence.desc()).limit(1))
        items = definitions(db)
        values, warnings = replay(db, through)
        return dict(definitions=items, initial=initial_states(db),
                    values={item.id: values.get(item.id, EMPTY) for item in items},
                    sequence=turn.sequence if turn else 0, turn_id=turn.id if turn else None,
                    warnings=warnings)


@router.post("/definitions")
@router.put("/definitions/{identifier}")
def definition(item: Definition, root: ProjectPath, identifier: str = ""):
    with transaction(root) as db:
        row = require(db, ItemDefinition, identifier) if identifier else ItemDefinition()
        name = item.name.strip()
        if not name:
            raise HTTPException(422, "请输入物品名称")
        other = db.scalar(select(ItemDefinition.id).where(ItemDefinition.name == name))
        if other and other != identifier:
            raise HTTPException(409, "物品名称重复")
        row.name, row.sort_order, row.enabled = name, item.sort_order, item.enabled
        if not identifier or "folder_path" in item.model_fields_set:
            row.folder_path = folder_path(item.folder_path)
        db.add(row)
        db.flush()
        return row


@router.delete("/definitions/{identifier}")
def remove(identifier: str, root: ProjectPath):
    with transaction(root) as db:
        row = require(db, ItemDefinition, identifier)
        if db.get(InitialItem, identifier) is not None or db.scalar(
            select(ItemChange.item_id).where(ItemChange.item_id == identifier).limit(1)
        ):
            raise HTTPException(409, "物品已有记录，可将其停用")
        db.delete(row)


@router.put("/initial/{item_id}")
def initial(item_id: str, item: Initial, root: ProjectPath):
    quantity = quantity_of(item.quantity)
    if quantity < 0:
        raise HTTPException(422, "初始物品数量不能为负")
    with transaction(root) as db:
        require(db, ItemDefinition, item_id)
        row = db.get(InitialItem, item_id)
        if row is None:
            row = InitialItem(item_id=item_id, **EMPTY)
            db.add(row)
        if (row.quantity, row.description) != (quantity, item.description):
            invalidate_checkpoints(db, 1)
        row.quantity, row.description = quantity, item.description
        db.flush()
        _, warnings = replay(db, item_id=item_id)
        return dict(warnings=warnings)


@router.get("/history")
def history(root: ProjectPath, through: int | None = None, turn_id: str | None = None,
            item_id: str | None = None, status: Literal["active", "archived", "inactive", "all"] = "active"):
    with transaction(root) as db:
        values, rows = replay(db, through, item_id=item_id, inactive=status != "active", history=True)
        return dict(values=values, history=[
            row for row in rows
            if (turn_id is None or row["turn_id"] == turn_id)
            and (status == "all" or row["status"] == status)
        ])


def version_data(db, gid, item_id):
    require(db, ItemDefinition, item_id)
    gen = require(db, Generation, gid)
    turn = require(db, Turn, gen.turn_id)
    scope = (ItemChange.generation_id == gid, ItemChange.item_id == item_id)
    rows = db.scalars(select(ItemChange).where(*scope).order_by(ItemChange.operation_order))
    operations = [(row.operation, row.value) for row in rows]
    values, _ = replay(db, turn.sequence - 1, item_id=item_id)
    before = values.get(item_id, EMPTY)
    active = turn.status == "active" and turn.selected_generation_id == gid
    return turn, scope, operations, before, active, edit_revision(before, operations)


@router.get("/versions/{gid}/{item_id}")
def version_state(gid: str, item_id: str, root: ProjectPath):
    with transaction(root) as db:
        _, _, operations, before, active, revision = version_data(db, gid, item_id)
        return dict(active=active, before=before, revision=revision,
                    operations=[dict(operation=op, value=value) for op, value in operations])


@router.put("/versions/{gid}/{item_id}")
def save(gid: str, item_id: str, items: list[Operation], root: ProjectPath, expected_revision: str):
    with transaction(root) as db:
        turn, scope, old, before, active, revision = version_data(db, gid, item_id)
        if not active:
            raise HTTPException(409, "只能编辑有效轮次的选中版本")
        if expected_revision != revision:
            raise HTTPException(409, "物品操作或轮前状态已改变，请重新加载后再编辑")
        operations = []
        state = before
        for item in items:
            if item.operation == "SET_DESCRIPTION":
                if not isinstance(item.value, str):
                    raise HTTPException(422, "物品描述必须是文本")
                value = item.value
            else:
                value = quantity_of(item.value)
            state, warning = apply(state, item.operation, value)
            if warning:
                raise HTTPException(422, warning)
            operations.append((item.operation, value))
        if operations != old:
            db.execute(delete(ItemChange).where(*scope))
            db.add_all(
                ItemChange(item_id=item_id, generation_id=gid, turn_id=turn.id,
                           operation_order=order, operation=op, value=value)
                for order, (op, value) in enumerate(operations)
            )
            invalidate_checkpoints(db, turn.sequence)
            db.flush()
        _, warnings = replay(db, item_id=item_id)
        return dict(warnings=[row for row in warnings if row["sequence"] > turn.sequence],
                    revision=edit_revision(before, operations))


@router.delete("/versions/{gid}/{item_id}")
def clear(gid: str, item_id: str, root: ProjectPath, expected_revision: str):
    return save(gid, item_id, [], root, expected_revision)
