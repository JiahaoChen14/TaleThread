"""Project inventory and version-scoped timeline replay."""
from decimal import Decimal, localcontext
from itertools import groupby
import math

from fastapi import HTTPException
from sqlalchemy import select

from .storage import Generation, InitialItem, ItemChange, ItemDefinition, Turn

SOURCE = "virtual:inventory"
EMPTY = {"quantity": 0, "description": ""}


def definitions(db):
    return list(db.scalars(select(ItemDefinition).order_by(ItemDefinition.sort_order, ItemDefinition.name)))


def initial_states(db, item_id=None):
    query = select(InitialItem)
    if item_id is not None:
        query = query.where(InitialItem.item_id == item_id)
    return {row.item_id: dict(quantity=row.quantity, description=row.description)
            for row in db.scalars(query)}


def finite(value):
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def quantity_of(value):
    if type(value) not in (int, float) or not finite(value):
        raise HTTPException(422, "物品数量必须是有限数字")
    return value if value else 0


def apply(before, operation, value):
    if operation == "SET_DESCRIPTION":
        return {**before, "description": value}, ""
    quantity = before["quantity"]
    if operation == "SET_QUANTITY":
        result = value
    elif type(quantity) is int and type(value) is int:
        result = quantity + value
    else:
        # Decimal addition prevents ordinary fractional quantities from leaving binary float residue.
        # The precision covers the full exponent range of finite SQLite/JSON doubles.
        with localcontext() as ctx:
            ctx.prec = 700
            total = Decimal(str(quantity)) + Decimal(str(value))
        if total < 0:
            return before, "操作会使物品数量为负，已跳过"
        result = float(total)
    if result < 0:
        return before, "操作会使物品数量为负，已跳过"
    if not finite(result):
        return before, "操作产生非有限物品数量，已跳过"
    return {**before, "quantity": result if result else 0}, ""


def replay(db, through=None, *, item_id=None, inactive=False, history=False):
    values = initial_states(db, item_id)
    rows = []
    query = (select(ItemChange, Turn.sequence, Turn.status, Turn.selected_generation_id, Generation.version)
             .join(Turn, Turn.id == ItemChange.turn_id)
             .join(Generation, Generation.id == ItemChange.generation_id)
             .where(Generation.turn_id == Turn.id))
    if through is not None:
        query = query.where(Turn.sequence <= through)
    if item_id is not None:
        query = query.where(ItemChange.item_id == item_id)
    if not inactive:
        query = query.where(Turn.status == "active", Turn.selected_generation_id == Generation.id)
    ordered = db.execute(query.order_by(Turn.sequence, Turn.id, Generation.version,
                                        ItemChange.operation_order, ItemChange.item_id))
    for sequence, round_rows in groupby(ordered, key=lambda row: row.sequence):
        selected_updates = {}
        for _, branch in groupby(round_rows, key=lambda row: row[0].generation_id):
            branch_updates = {}
            for change, _, turn_status, selected_id, version in branch:
                status = ("archived" if turn_status == "archived" else
                          "active" if turn_status == "active" and selected_id == change.generation_id else
                          "inactive")
                key = change.item_id
                before = branch_updates.get(key, values.get(key, EMPTY))
                after, warning = apply(before, change.operation, change.value)
                branch_updates[key] = after
                if status == "active":
                    selected_updates[key] = after
                if history or warning:
                    rows.append(dict(item_id=key, sequence=sequence, turn_id=change.turn_id,
                                     generation_id=change.generation_id, version=version, status=status,
                                     operation_order=change.operation_order, operation=change.operation,
                                     value=change.value, before=before, after=after, warning=warning))
        values.update(selected_updates)
    return values, rows


def section(db, through):
    values, _ = replay(db, through)
    lines = []
    for item in definitions(db):
        state = values.get(item.id, EMPTY)
        quantity = state["quantity"]
        if item.enabled and quantity > 0:
            amount = str(quantity).removesuffix(".0")
            description = state["description"]
            lines.append(f"{item.name} × {amount}" + (f"：{description}" if description else ""))
    return "[主角物品清单]\n" + ("\n".join(lines) or "当前没有已记录的持有物品")
