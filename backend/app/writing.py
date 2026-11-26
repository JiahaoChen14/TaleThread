import json
from fastapi import HTTPException
from sqlalchemy import func, select, update
from . import providers
from .config import config
from .context import build_context, render
from .files import files, prompt, read, revision
from .storage import Checkpoint, MemoryRevision, Turn, Generation


def next_sequence(db):
    latest = db.scalar(select(func.max(Turn.sequence)).where(Turn.status == "active"))
    return (latest or 0) + 1


def available(turn):
    if turn.status == "archived":
        raise HTTPException(409, "归档轮次只读")


def versions(db, turn_id):
    return list(
        db.scalars(select(Generation).where(Generation.turn_id == turn_id).order_by(Generation.version))
    )


def invalidate(db, root, sequence):
    # Capture external editor changes against the head that authored them.
    for key in files(root):
        if key.startswith(
            (
                "memory/events/",
                "memory/summaries/",
                "memory/characters/",
                "memory/organizations/",
                "memory/locations/",
            )
        ):
            revision(db, key, read(root, key))
    db.flush()
    db.execute(
        update(MemoryRevision).where(MemoryRevision.through_sequence >= sequence).values(stale=True)
    )
    db.execute(
        update(Checkpoint)
        .where(Checkpoint.status == "valid", Checkpoint.covered_through_sequence >= sequence)
        .values(status="stale")
    )


def select_version(db, root, turn, version):
    available(turn)
    if version.turn_id != turn.id:
        raise HTTPException(422, "版本属于其他轮次")
    if turn.selected_generation_id != version.id:
        if turn.selected_generation_id:
            invalidate(db, root, turn.sequence)
        turn.selected_generation_id = version.id
        turn.outline = version.outline


def append(db, root, turn, kind, value):
    available(turn)
    cfg = config()
    parent = db.get(Generation, turn.selected_generation_id) if turn.selected_generation_id else None
    if turn.status == "pending":
        turn.sequence = next_sequence(db)
    outline = turn.outline
    note = ""
    model = cfg.generation_model
    if kind == "generate":
        outline = value or outline
        from . import rag

        hits = rag.search(db, root, outline, rag.valid_ids(db, turn.sequence), before=turn.sequence)
        snapshot = build_context(db, root, turn.sequence, outline, cfg, hits)
        body = providers.generate(cfg, render(snapshot))
    else:
        if parent is None:
            raise HTTPException(409, "请先生成正文")
        snapshot = json.loads(parent.context_snapshot)
        if kind == "rewrite":
            note = value
            task = f"{prompt(root, 'rewrite')}\n\n原始上下文快照\n{render(snapshot)}\n\n原始粗纲\n{outline}\n\n完整原始正文\n{parent.output_text}\n\n修改要求\n{note}"
            body = providers.generate(cfg, task)
        else:
            body, model = value, "manual"
    last = db.scalar(select(func.max(Generation.version)).where(Generation.turn_id == turn.id)) or 0
    version = Generation(
        turn_id=turn.id,
        version=last + 1,
        parent_id=parent.id if parent else None,
        kind=kind,
        outline=outline,
        revision_prompt=note,
        output_text=body,
        context_snapshot=json.dumps(snapshot, ensure_ascii=False),
        model_name=model,
    )
    db.add(version)
    db.flush()
    select_version(db, root, turn, version)
    turn.status = "active"
    return version
