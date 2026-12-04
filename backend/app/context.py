from dataclasses import dataclass, field

from fastapi import HTTPException
from sqlalchemy import select

from . import providers, rag, writing_constraints
from .files import SETTING_PREFIXES, documents, read, setting_terms
from .inventory_state import SOURCE as INVENTORY_SOURCE, section as inventory_section
from .storage import FEEDBACK_PROMPTS, Checkpoint, Generation, Turn


DEFAULT_PROMPT_FILES = {
    "prompts/generate.md": "生成任务",
    "prompts/system.md": "系统写作规则",
    "prompts/style.md": "写作风格",
}
EXPERIENCE_CATEGORY = "作者确认的写作经验"
CONSTRAINT_CATEGORY = "作者写作约束"
CONSTRAINT_VERSION_KEY = "作者写作约束版本 ID"
CONSTRAINT_GUIDANCE = "按以下约束撰写正文。当前剧情纲领和正式设定仍是剧情事实的依据。"


@dataclass
class Unit:
    category: str
    source: str
    text: str
    priority: int
    reason: str
    order: tuple = ()
    metadata: dict = field(default_factory=dict)
    selected: bool = False

    def record(self):
        return dict(
            category=self.category,
            source=self.source,
            priority=self.priority,
            required=self.priority < 2,
            estimated_tokens=providers.estimate_tokens(self.text),
            reason=self.reason,
            selected=self.selected,
            **self.metadata,
        )


def render(snapshot):
    return "\n\n".join(
        f"【{key}】\n" + (CONSTRAINT_GUIDANCE + "\n\n" if key == CONSTRAINT_CATEGORY else "") + value
        for key, value in snapshot.items() if key != CONSTRAINT_VERSION_KEY
    )


def assemble(units):
    sections = {}
    for unit in sorted(units, key=lambda u: (u.category == "当前粗纲", u.priority, u.order)):
        sections.setdefault(unit.category, []).append(unit.text)
        if unit.category == CONSTRAINT_CATEGORY:
            sections[CONSTRAINT_VERSION_KEY] = [unit.metadata["constraint_version_id"]]
    return {label: "\n\n".join(parts) for label, parts in sections.items()}


def constraint_units(db):
    row = writing_constraints.current(db)
    if row is None or not row.markdown.strip():
        return []
    return [Unit(
        CONSTRAINT_CATEGORY, f"写作约束 V{row.version}", row.markdown, 1, "完整生效文档",
        metadata={"constraint_version_id": row.id, "constraint_version": row.version},
    )]


def report(cfg, count, method, units, filtered=()):
    categories = dict.fromkeys(
        ("提示词与粗纲", "世界观", "相关设定与状态", "最近剧情", "检索记忆"), 0
    )
    selected, excluded = [], list(filtered)
    for unit in units:
        item = unit.record()
        if unit.selected:
            selected.append(item)
            category = "提示词与粗纲" if unit.priority == 0 else unit.category
            categories[category] = categories.get(category, 0) + item["estimated_tokens"]
        else:
            excluded.append(item)
    return dict(
        token_budget=cfg.token_budget,
        input_token_count=count,
        token_count_method=method,
        category_count_method="estimate",
        categories=categories,
        selected=selected,
        excluded=excluded,
    )


def check_required(cfg, task, units, label):
    count, method = providers.count_tokens(cfg, task)
    if count > cfg.token_budget:
        sources = "、".join(
            f"{u.source}（估算 {providers.estimate_tokens(u.text)}）" for u in units
        )
        raise HTTPException(
            422, f"{label}超过输入预算：{count}/{cfg.token_budget} Token ({method})。{sources}"
        )
    return count, method


def checkpoints_before(db, sequence):
    return set(db.scalars(select(Checkpoint.id).where(
        Checkpoint.status == "valid", Checkpoint.covered_through_sequence < sequence
    )))


def setting_documents(db, root, valid, sequence, unavailable, *, record_revisions=True,
                      ignore_revision_cutoff=()):
    return documents(
        db, root, valid, sequence, prefixes=SETTING_PREFIXES, full_text=True,
        unavailable=unavailable, record_revisions=record_revisions,
        ignore_revision_cutoff=ignore_revision_cutoff,
    )


def build_context(db, root, sequence, outline, cfg, setting_files=(), prompt_files=None):
    pending_files = set(setting_files)
    include_inventory = INVENTORY_SOURCE in pending_files
    pending_files.discard(INVENTORY_SOURCE)
    required = []
    for path in DEFAULT_PROMPT_FILES if prompt_files is None else dict.fromkeys(prompt_files):
        if not path.startswith("prompts/"):
            raise HTTPException(422, "请选择 prompts 目录中的文件")
        if path.casefold() in FEEDBACK_PROMPTS:
            raise HTTPException(422, "反馈分析提示词仅用于写作反馈")
        label = DEFAULT_PROMPT_FILES.get(path, f"提示词 · {path.removeprefix('prompts/')}")
        required.append(Unit(label, path, read(root, path), 0, "项目提示词"))
    required.append(Unit("当前粗纲", "本轮粗纲", outline, 0, "本轮粗纲"))
    valid = checkpoints_before(db, sequence)
    unavailable = {}
    manual_exceptions = pending_files.copy() if not cfg.restrict_manual_settings_by_turn else ()
    for key, meta, body, _ in setting_documents(
        db, root, valid, sequence, unavailable, ignore_revision_cutoff=manual_exceptions
    ):
        world = key.startswith("memory/world/")
        chosen = key in pending_files
        pending_files.discard(key)
        if chosen or world or any(word in outline for word in setting_terms(meta)):
            required.append(
                Unit(
                    "世界观" if world else "相关设定与状态",
                    key,
                    f"[{key}]\n{body}",
                    1,
                    "手动选择设定文件" if chosen else ("全量世界观" if world else "粗纲命中别称或关键词"),
                    (key,),
                )
            )
    if pending_files:
        details = "、".join(
            f"{key}（{unavailable.get(key, '文件不存在或不属于设定目录')}）"
            for key in sorted(pending_files)
        )
        raise HTTPException(422, f"第 {sequence} 轮无法引用所选设定：{details}")
    from .character_state import PREFIX, sections, sync
    from .storage import CharacterProfile
    characters = [u for u in required if u.source.startswith(PREFIX)]
    if characters:
        sync(db, root)
        profiles = {p.path: p.id for p in db.scalars(select(CharacterProfile).where(
            ~CharacterProfile.archived, CharacterProfile.path.in_([u.source for u in characters])))}
        blocks = sections(db, list(profiles.values()), sequence - 1)
        for unit in required:
            if unit.category == "相关设定与状态":
                unit.metadata["static_text"] = unit.text
                if unit.source in profiles:
                    identifier = profiles[unit.source]
                    unit.metadata["character_id"] = identifier
                    unit.text += blocks[identifier]
    if include_inventory:
        required.append(Unit(
            "相关设定与状态", INVENTORY_SOURCE, inventory_section(db, sequence - 1),
            1, "手动选择主角物品清单", (INVENTORY_SOURCE,), {"source_type": "dynamic_inventory"},
        ))
    required.extend(constraint_units(db))
    snapshot = assemble(required)
    label = (
        "P0 提示词与粗纲"
        if not any(u.priority == 1 for u in required)
        else "必需的提示词、粗纲、设定与写作约束"
    )
    count, method = check_required(cfg, render(snapshot), required, label)
    retrieval = {"excluded": []}
    hits = rag.search(
        db, root, outline, valid, before=sequence, report=retrieval, candidates_only=True
    )
    top_k = rag.preferences(root).top_k
    recent = db.execute(
        select(Turn.sequence, Generation.output_text)
        .join(Generation, Generation.id == Turn.selected_generation_id)
        .where(Turn.status == "active", Turn.sequence < sequence)
        .order_by(Turn.sequence.desc())
        .limit(cfg.recent_turns)
    )
    optional = [
        Unit("最近剧情", f"第 {n} 轮", f"第 {n} 轮\n{body}", 2, "最近有效轮次", (n,))
        for n, body in recent
    ]
    for hit in sorted(hits, key=lambda h: (h["distance"], h["source_file"], h["chunk_index"])):
        key = hit["source_file"]
        seq = hit.get("story_sequence")
        order = (
            seq is None,
            seq or 0,
            key,
            hit.get("line_index", hit["chunk_index"]),
            hit.get("part_index", 0),
            hit["chunk_index"],
        )
        metadata = {
            k: hit[k]
            for k in (
                "distance",
                "story_sequence",
                "memory_type",
                "memory_id",
                "line_index",
                "document_id",
                "part_index",
            )
            if k in hit
        }
        optional.append(
            Unit(
                "检索记忆",
                key,
                f"[{key}]\n{hit['text']}",
                3,
                "按 Cosine Distance 选入",
                order,
                metadata,
            )
        )

    chosen, count = select_optional(cfg, required, optional, top_k, count, method)
    for unit in chosen:
        unit.selected = True
    return assemble(chosen), report(cfg, count, method, required + optional, retrieval["excluded"])


MAX_OPTIONAL_COUNTS = 12


def select_optional(cfg, required, optional, top_k, count, method, render_trial=None):
    if render_trial is None:
        render_trial = lambda units: render(assemble(units))
    initial = []
    used = count
    rag_count = 0
    labels = {unit.category for unit in required}
    for unit in optional:
        if unit.priority == 3 and rag_count >= top_k:
            if method == "API":
                break
            unit.reason = "已达 Top-K"
            continue
        prefix = "\n\n" if unit.category in labels else f"\n\n【{unit.category}】\n"
        cost = providers.estimate_tokens(prefix + unit.text)
        if used + cost > cfg.token_budget:
            if method == "API":
                # Verify this priority boundary before filling lower-priority slots.
                break
            unit.reason = "本地估算超过预算"
            continue
        initial.append(unit)
        labels.add(unit.category)
        used += cost
        rag_count += int(unit.priority == 3)

    if method == "estimate":
        while initial:
            trial = required + initial
            estimated = providers.estimate_request(render_trial(trial))
            if estimated <= cfg.token_budget:
                return trial, estimated
            initial.pop().reason = "本地估算超过预算"
        return required, count

    chosen = list(required)
    cursor = 0
    rag_count = 0
    batch_size = len(initial) or 1
    measurements = {}
    while cursor < len(optional):
        if optional[cursor].priority == 3 and rag_count == top_k:
            for unit in optional[cursor:]:
                unit.reason = "已达 Top-K"
            break
        # Recent turns precede distance-ranked RAG candidates.
        batch = optional[cursor:cursor + batch_size]
        excess = sum(u.priority == 3 for u in batch) - (top_k - rag_count)
        if excess > 0:
            batch = batch[:-excess]
        trial = chosen + batch
        key = tuple(id(u) for u in trial[len(required):])
        if key not in measurements:
            if len(measurements) >= MAX_OPTIONAL_COUNTS:
                for unit in optional[cursor:]:
                    unit.reason = "复核次数已达上限，未逐条确认"
                break
            measured, source = providers.count_tokens(cfg, render_trial(trial))
            if source != "API":
                for unit in optional[cursor:]:
                    unit.reason = "计数接口不可用，沿用已复核请求"
                break
            measurements[key] = measured
        measured = measurements[key]
        if measured <= cfg.token_budget:
            chosen = trial
            count = measured
            rag_count += sum(u.priority == 3 for u in batch)
        elif len(batch) > 1:
            batch_size = len(batch) // 2
            continue
        else:
            batch[0].reason = "模型接口复核完整请求超过预算"
        cursor += len(batch)
        batch_size = len(optional) - cursor
    return chosen, count
