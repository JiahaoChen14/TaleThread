import json
from dataclasses import asdict
from fastapi import HTTPException
from sqlalchemy import func, or_, select, update
from . import providers
from .config import config
from .context import (
    CONSTRAINT_CATEGORY, CONSTRAINT_VERSION_KEY, EXPERIENCE_CATEGORY, Unit, assemble, build_context,
    check_required, constraint_units, render, report,
)
from .files import SETTING_PREFIXES, files, prompt, read, revision
from .inventory_state import SOURCE as INVENTORY_SOURCE, section as inventory_section
from .storage import Checkpoint, MemoryRevision, Turn, Generation


def next_sequence(db):
    latest = db.scalar(select(func.max(Turn.sequence)).where(Turn.status == "active"))
    return (latest or 0) + 1


def available(turn):
    if turn.status == "archived":
        raise HTTPException(409, "归档轮次只读")


def versions(db, turn_id):
    return list(
        db.scalars(
            select(Generation).where(Generation.turn_id == turn_id).order_by(Generation.version)
        )
    )


def invalidate(db, root, sequence, *, preserve_settings=False):
    # Capture external editor changes against the head that authored them.
    for key in files(root):
        if key.startswith(
            (
                "memory/events/",
                "memory/summaries/",
                "memory/characters/",
                "memory/organizations/",
                "memory/locations/",
                "memory/items/",
            )
        ):
            revision(db, key, read(root, key))
    db.flush()
    affected = update(MemoryRevision).where(MemoryRevision.through_sequence >= sequence)
    if preserve_settings:
        affected = affected.where(
            ~or_(*(MemoryRevision.path.startswith(prefix) for prefix in SETTING_PREFIXES))
        )
    db.execute(affected.values(stale=True))
    invalidate_checkpoints(db, sequence)


def invalidate_checkpoints(db, sequence):
    db.execute(
        update(Checkpoint)
        .where(Checkpoint.status == "valid", Checkpoint.covered_through_sequence >= sequence)
        .values(status="stale")
    )


def select_version(db, root, turn, version, *, preserve_settings=False):
    available(turn)
    if version.turn_id != turn.id:
        raise HTTPException(422, "版本属于其他轮次")
    if turn.selected_generation_id != version.id:
        if turn.selected_generation_id:
            invalidate(db, root, turn.sequence, preserve_settings=preserve_settings)
        turn.selected_generation_id = version.id
        turn.outline = version.outline


def append(db, root, turn, kind, value, setting_files=(), prompt_files=None):
    available(turn)
    cfg = config()
    parent = (
        db.get(Generation, turn.selected_generation_id) if turn.selected_generation_id else None
    )
    if turn.status == "pending":
        turn.sequence = next_sequence(db)
    outline = turn.outline
    note = ""
    context_report = None
    model = cfg.generation_model
    if kind == "generate":
        outline = value or outline
        snapshot, context_report = build_context(
            db, root, turn.sequence, outline, cfg, setting_files, prompt_files
        )
        task = render(snapshot)
    else:
        if parent is None:
            raise HTTPException(409, "请先生成正文")
        snapshot = json.loads(parent.context_snapshot)
        if kind == "rewrite":
            from .character_state import legacy_settings, sections
            origin = parent
            while origin.kind == "edit" and origin.parent_id:
                origin = db.get(Generation, origin.parent_id)
            prior = origin.context_report or {}
            sources = [
                dict(item) for item in prior.get("snapshot_sources", prior.get("selected", []))
                if item["category"] not in {EXPERIENCE_CATEGORY, CONSTRAINT_CATEGORY}
            ]
            settings = sorted((item for item in sources if item["category"] == "相关设定与状态"),
                              key=lambda item: item["source"])
            if not settings or not all(
                "static_text" in item or item["source"] == INVENTORY_SOURCE for item in settings
            ):
                settings = legacy_settings(db, root, snapshot, sources, origin.created_at)
                if settings:
                    sources = [s for s in sources if s["category"] != "相关设定与状态"] + settings
            inventory_text = None
            static_parts = []
            if settings:
                ids = [item["character_id"] for item in settings if "character_id" in item]
                blocks = sections(db, ids, turn.sequence - 1)
                parts = []
                for item in settings:
                    if item["source"] == INVENTORY_SOURCE:
                        inventory_text = part = inventory_section(db, turn.sequence - 1)
                    else:
                        part = item["static_text"] + blocks.get(item.get("character_id"), "")
                        static_parts.append(part)
                    item["estimated_tokens"] = providers.estimate_tokens(part)
                    parts.append(part)
                snapshot["相关设定与状态"] = "\n\n".join(parts)
            note = value
            outline = parent.outline
            rewrite = prompt(root, "rewrite")
            snapshot.pop(EXPERIENCE_CATEGORY, None)
            snapshot.pop(CONSTRAINT_CATEGORY, None)
            snapshot.pop(CONSTRAINT_VERSION_KEY, None)
            constraints = constraint_units(db)

            def rewrite_task(current_snapshot):
                return (
                    f"{rewrite}\n\n原始上下文快照\n{render(current_snapshot)}\n\n原始粗纲\n{outline}"
                    f"\n\n完整原始正文\n{parent.output_text}\n\n修改要求\n{note}"
                )

            units = [
                Unit("重写提示词", "prompts/rewrite.md", rewrite, 0, "重写必需"),
                Unit("原始粗纲", "原始粗纲", outline, 0, "重写必需"),
                Unit("修改要求", "修改要求", note, 0, "重写必需"),
                Unit(
                    "原始正文",
                    f"第 {turn.sequence} 轮 V{parent.version}",
                    parent.output_text,
                    1,
                    "重写必需",
                ),
            ]
            for category, text in snapshot.items():
                if category == "相关设定与状态" and inventory_text is not None:
                    if static_parts:
                        units.append(Unit(category, f"原始快照 · {category}", "\n\n".join(static_parts),
                                          1, "沿用原始上下文"))
                    units.append(Unit(category, INVENTORY_SOURCE, inventory_text, 1,
                                      "刷新原始快照中的主角物品清单",
                                      metadata={"source_type": "dynamic_inventory"}))
                    continue
                units.append(Unit(category, f"原始快照 · {category}", text, 1, "沿用原始上下文"))
            units.extend(constraints)
            snapshot.update(assemble(constraints))
            task = rewrite_task(snapshot)
            count, method = check_required(cfg, task, units, "重写完整请求")
            for unit in units:
                unit.selected = True
            context_report = report(cfg, count, method, units)
            if sources:
                context_report["snapshot_sources"] = sources
        else:
            body, model = value, "manual"
    if context_report is not None:
        context_report["local_input_estimate"] = providers.estimate_request(task)
        result = providers.generate(cfg, task)
        body = result.text
        usage = asdict(result)
        usage.pop("text")
        context_report["preflight_token_count"] = context_report["input_token_count"]
        context_report["preflight_count_method"] = context_report["token_count_method"]
        if result.prompt_token_count is not None:
            context_report.update(
                input_token_count=result.prompt_token_count, token_count_method="API"
            )
        context_report.update(
            usage,
            generation_max_output_tokens=cfg.generation_max_output_tokens,
            hit_output_limit=(
                result.finish_reason in {"MAX_TOKENS", "length"}
                if result.finish_reason
                else (
                    True
                    if result.candidates_token_count == cfg.generation_max_output_tokens
                    else None
                )
            ),
        )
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
        context_report=context_report,
    )
    db.add(version)
    db.flush()
    # Settings confirmed during the working turn remain available for the next turn.
    preserve_settings = parent is not None and turn.sequence == next_sequence(db) - 1
    select_version(db, root, turn, version, preserve_settings=preserve_settings)
    turn.status = "active"
    return version
