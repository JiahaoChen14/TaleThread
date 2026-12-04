import hashlib
import json
from contextlib import contextmanager

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import load_only

from . import providers, writing_constraints
from .config import atomic_text, config
from .feedback_diff import analysis_change, comparable, compare
from .files import file_path, read
from .storage import (
    FEEDBACK_UPDATE, REFLECTIONS, FeedbackAnalysis, FeedbackSettings, Generation, Turn,
    locks, transaction,
)

AI_KINDS = {"generate", "rewrite"}
running = set()

UPDATE_INPUT = "\n\n本次学习资料（JSON）\n"
USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens", "reasoning_tokens")


def enabled(db):
    settings = db.get(FeedbackSettings, 1)
    return settings is None or settings.enabled


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def serialized(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def baseline(db, turn, target):
    if target is None or target.turn_id != turn.id:
        return None
    current = target
    seen = set()
    while current and current.turn_id == turn.id and current.id not in seen:
        if current.kind in AI_KINDS:
            return current
        if current.kind != "edit" or not current.parent_id:
            break
        seen.add(current.id)
        current = db.get(Generation, current.parent_id)
    return None


def version_info(version):
    if version:
        return dict(id=version.id, version=version.version, kind=version.kind)
    return None


def turn_view(db, turn, full=False):
    target = db.get(Generation, turn.selected_generation_id) if turn.selected_generation_id else None
    source = baseline(db, turn, target)
    status = "missing_baseline"
    if source:
        if source.id == target.id:
            status = "ai_selected"
        elif comparable(source.output_text) == comparable(target.output_text):
            status = "unchanged"
        else:
            status = "changed"
    item = dict(
        turn_id=turn.id, sequence=turn.sequence, turn_status=turn.status, status=status,
        outline=turn.outline if full else turn.outline[:200],
        source=version_info(source), target=version_info(target),
    )
    if full:
        item.update(
            outline=source.outline if source else turn.outline,
            source_hash=digest(source.output_text) if source else None,
            target_hash=digest(target.output_text) if target else None,
            blocks=compare(source.output_text, target.output_text, turn.id)
            if status == "changed" else [],
        )
    return item


def selected_turns(db, ids=None):
    statement = select(Turn).where(Turn.selected_generation_id.is_not(None)).order_by(
        Turn.sequence, Turn.created_at, Turn.id,
    )
    if ids is not None:
        statement = statement.where(Turn.id.in_(ids))
    return list(db.scalars(statement))


def selection_of(turns):
    return [
        dict(
            turn_id=t["turn_id"], sequence=t["sequence"], turn_status=t["turn_status"],
            source_generation_id=t["source"]["id"] if t["source"] else None,
            target_generation_id=t["target"]["id"] if t["target"] else None,
            source_hash=t["source_hash"], target_hash=t["target_hash"],
        )
        for t in turns
    ]


def preview(db, root, ids, cfg, note=""):
    selected = selected_turns(db, ids)
    if set(ids) != {turn.id for turn in selected}:
        raise HTTPException(422, "所选轮次不存在或尚无正文，请刷新轮次列表")
    turns = [turn_view(db, turn, full=True) for turn in selected]
    payload = []
    stats = dict(insert=0, delete=0, replace=0, diff_characters=0, changed_turns=0)
    for turn in turns:
        changes = [block for block in turn["blocks"] if "diff_id" in block]
        stats["changed_turns"] += bool(changes)
        for block in changes:
            stats[block["change_type"]] += 1
            stats["diff_characters"] += len(block["before"]) + len(block["after"])
            payload.append(dict(
                turn_sequence=turn["sequence"], turn_id=turn["turn_id"], outline=turn["outline"],
                change=analysis_change(block),
            ))
    base = writing_constraints.current(db)
    base_id = base.id if base else None
    markdown = base.markdown if base else ""
    prompt = read(root, FEEDBACK_UPDATE)
    task = prompt + UPDATE_INPUT + serialized({
        "current_constraints_markdown": markdown, "diffs": payload, "author_note": note,
    })
    estimate = providers.estimate_request(task)
    reason = ""
    if not enabled(db):
        reason = "当前作品的写作反馈已关闭"
    elif not turns:
        reason = "请先选择轮次"
    elif any(t["status"] == "missing_baseline" for t in turns):
        reason = "所选轮次中有版本无法找到 AI 基准，请取消勾选该轮"
    elif not payload:
        reason = "所选轮次没有可分析的人工修改"
    elif not prompt.strip():
        reason = "请在 Prompt 管理中补全反馈更新提示词"
    elif estimate + cfg.feedback_max_output_tokens > cfg.feedback_token_budget:
        reason = "完整请求超过模型输入预算，请缩小分析范围"
    elif not cfg.text_ready("feedback"):
        reason = "请先在工作室设置中填写反馈分析的 API Key、Base URL 和模型名称"
    fingerprint = digest(serialized([
        selection_of(turns), base_id, task,
        cfg.feedback_model, str(cfg.feedback_base_url), cfg.feedback_protocol,
        cfg.feedback_chat_token_limit if cfg.feedback_protocol == "chat_completions" else None,
        cfg.feedback_token_budget, cfg.feedback_max_output_tokens,
    ]))
    return dict(
        turns=turns, analysis_input=payload, author_note=note, base_version_id=base_id,
        selected_turns=len(turns), **stats, estimated_input_tokens=estimate,
        token_budget=cfg.feedback_token_budget, reserved_output_tokens=cfg.feedback_max_output_tokens,
        model_name=cfg.feedback_model, blocked_reason=reason, fingerprint=fingerprint,
    ), task, markdown


@contextmanager
def reflection_transaction(root):
    created = []

    def save(analysis):
        if not (analysis.result or {}).get("analysis_summary") or analysis.summary_file is not None:
            return
        key = f"{REFLECTIONS}/{analysis.created_at[:10]}-{analysis.id}.md"
        path = file_path(root, key)
        if not path.is_file():
            atomic_text(path, analysis.result["analysis_summary"] + "\n")
            created.append(path)
        analysis.summary_file = key

    with locks[root]:
        try:
            with transaction(root) as db:
                yield db, save
        except Exception:
            for path in created:
                path.unlink(missing_ok=True)
            raise


def backfill_reflections(root):
    with reflection_transaction(root) as (db, save):
        for analysis in db.scalars(
            select(FeedbackAnalysis).options(load_only(
                FeedbackAnalysis.created_at, FeedbackAnalysis.result, FeedbackAnalysis.summary_file,
            )).where(
                FeedbackAnalysis.status == "legacy", FeedbackAnalysis.result.is_not(None),
                FeedbackAnalysis.summary_file.is_(None),
            )
        ):
            save(analysis)


def reflection(root, analysis):
    key = analysis.summary_file
    with locks[root]:
        if key and file_path(root, key).is_file():
            return {"summary_file": key, "summary_text": read(root, key)}
    return {"summary_file": None, "summary_text": None}


def analyze(root, ids, fingerprint, note=""):
    cfg = config()
    with locks[root]:
        if root in running:
            raise HTTPException(409, "此作品的反馈分析正在执行")
        with transaction(root) as db:
            prepared, task, markdown = preview(db, root, ids, cfg, note)
            if prepared["fingerprint"] != fingerprint:
                raise HTTPException(409, "正文版本、现行约束、补充说明、分析设置或提示词已更改，请重新预览")
            if prepared["blocked_reason"]:
                raise HTTPException(422, prepared["blocked_reason"])
        running.add(root)
    try:
        analysis = FeedbackAnalysis(
            selection=selection_of(prepared["turns"]), diff_data=prepared,
            model_name=cfg.feedback_model, source="learning", status="failed",
            base_version_id=prepared["base_version_id"],
        )
        provider_error = None
        try:
            response = providers.summarize(cfg, task, use="feedback")
        except HTTPException as exc:
            analysis.error = str(exc.detail)
            provider_error = exc
        else:
            analysis.raw_response = response.text
            analysis.usage = {field: getattr(response, field) for field in USAGE_FIELDS}
            if response.incomplete_reason:
                analysis.error = f"模型未完整返回（{response.incomplete_reason}）"
            elif len(response.text) > writing_constraints.MAX_MARKDOWN:
                analysis.error = "模型返回的写作约束超过文档长度上限"
            elif response.text == markdown or (not response.text.strip() and not markdown.strip()):
                analysis.status = "no_change"
                analysis.proposed_markdown = markdown
                analysis.constraint_version_id = analysis.base_version_id
            elif not response.text.strip():
                analysis.error = "模型返回了空文档，现行约束继续生效"
            else:
                analysis.status = "pending"
                analysis.proposed_markdown = response.text
        with transaction(root) as db:
            db.add(analysis)
        if provider_error is not None:
            raise provider_error
        return analysis
    finally:
        with locks[root]:
            running.remove(root)
