from pathlib import PurePosixPath
from sqlalchemy import select
from fastapi import HTTPException
from .files import documents, prompt
from .storage import Turn, Generation, Checkpoint


def budget_sections(required, sections, token_budget):
    # Conservative character estimate for Chinese. Keep the outline and rules intact.
    limit = token_budget
    used = sum(len(value) for value in required.values())
    if used > limit:
        raise HTTPException(422, "大纲、提示词和匹配的完整设定超过预算，请增大 Token 预算")
    result = dict(required)
    remaining = limit - used
    nonempty = [(k, v) for k, v in sections.items() if v]
    for i, (label, value) in enumerate(nonempty):
        allowance = max(0, remaining // (len(nonempty) - i))
        clipped = value[-allowance:] if label == "最近剧情" and allowance else value[:allowance]
        if clipped:
            result[label] = clipped
            remaining -= len(clipped)
    return result


def build_context(db, root, sequence, outline, cfg, hits=()):
    fixed = {
        "生成任务": prompt(root, "generate"),
        "系统写作规则": prompt(root, "system"),
        "写作风格": prompt(root, "style"),
        "当前粗纲": outline,
    }
    valid = set(
        db.scalars(
            select(Checkpoint.id).where(
                Checkpoint.status == "valid", Checkpoint.covered_through_sequence < sequence
            )
        )
    )
    world, entities = [], []
    for key, meta, body, _ in documents(
        db,
        root,
        valid,
        sequence,
        prefixes=(
            "memory/world/",
            "memory/characters/",
            "memory/organizations/",
            "memory/locations/",
            "worldbook/",
        ),
        full_text=True,
    ):
        folder = key.split("/")[1] if key.startswith("memory/") else "worldbook"
        name = str(meta.get("name") or PurePosixPath(key).stem)
        words = []
        for field in ("aliases", "keywords"):
            values = meta.get(field, [])
            words.extend(values if isinstance(values, list) else [values])
        if folder == "world":
            world.append(f"[{key}]\n{body}")
        elif folder in {"characters", "organizations", "locations", "worldbook"} and any(
            str(w) and str(w) in outline for w in [name, PurePosixPath(key).stem, *words]
        ):
            entities.append(f"[{key}]\n{body}")
    recent = list(
        db.execute(
            select(Turn.sequence, Generation.output_text)
            .join(Generation, Generation.id == Turn.selected_generation_id)
            .where(Turn.status == "active", Turn.sequence < sequence)
            .order_by(Turn.sequence.desc())
            .limit(cfg.recent_turns)
        )
    )
    for label, cards in (("世界观", world), ("相关设定与状态", entities)):
        if cards:
            fixed[label] = "\n".join(cards)
    sections = {
        "检索记忆": "\n\n".join(f"[{h['source_file']}]\n{h['text']}" for h in hits),
        "最近剧情": "\n".join(f"第 {n} 轮\n{body}" for n, body in reversed(recent)),
    }
    snapshot = budget_sections(fixed, sections, cfg.token_budget)
    snapshot["当前粗纲"] = snapshot.pop("当前粗纲")
    return snapshot


def render(snapshot):
    return "\n\n".join(f"【{k}】\n{v}" for k, v in snapshot.items())
