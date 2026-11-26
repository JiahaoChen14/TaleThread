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
        raise HTTPException(422, "大纲和固定提示词超过预算，请增大 Token 预算")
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
    for key, meta, body, _ in documents(db, root, valid, sequence):
        folder = key.split("/")[-2]
        name = str(meta.get("name") or PurePosixPath(key).stem)
        words = meta.get("keywords", [])
        if isinstance(words, str):
            words = [words]
        if folder == "world":
            world.append(f"[{key}]\n{body}")
        elif folder in {"characters", "organizations", "locations", "worldbook"} and any(
            str(w) and str(w) in outline for w in [name, *(words if isinstance(words, list) else [])]
        ):
            entities.append(f"[{key}]\n{body}")
    recent = list(
        db.execute(
            select(Turn.sequence, Generation.output_text)
            .join(Generation, Generation.id == Turn.selected_generation_id)
            .where(Turn.status == "active", Turn.sequence < sequence)
            .order_by(Turn.sequence.desc())
            .limit(3)
        )
    )
    sections = {
        "世界观": "\n".join(world),
        "相关设定与状态": "\n".join(entities),
        "最近剧情": "\n".join(f"第 {n} 轮\n{body}" for n, body in reversed(recent)),
        "检索记忆": "\n\n".join(f"[{h['source_file']}]\n{h['text']}" for h in hits),
    }
    return budget_sections(fixed, sections, cfg.token_budget)


def render(snapshot):
    return "\n\n".join(f"【{k}】\n{v}" for k, v in snapshot.items())
