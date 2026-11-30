import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from fastapi import HTTPException
from sqlalchemy import func, select, update
from . import providers
from .config import atomic_text, config
from .files import file_path, prompt
from .storage import Checkpoint, Generation, Turn, locks, require, transaction, uid
from .writing import invalidate

logger = logging.getLogger(__name__)
summary_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="auto-summary")
auto_jobs = {}


@dataclass
class AutoSummaryResult:
    warning: str = ""
    debug_detail: dict | None = None


SUMMARY_FORMAT = (
    "\n\n输出格式：按故事顺序每行一条独立信息，以「- [类型] 」开头。"
    "类型限事件、人物、关系、认知、世界、未解决、更正。没有新增信息时返回空内容。"
    "省略标题、分析和评价。"
)


def progress(db):
    last = (
        db.scalar(
            select(func.max(Checkpoint.covered_through_sequence)).where(
                Checkpoint.status == "valid"
            )
        )
        or 0
    )
    pending = db.scalar(
        select(func.count()).select_from(Turn).where(Turn.status == "active", Turn.sequence > last)
    )
    return last, pending


def summary_rows(db, after, through=None):
    stmt = (
        select(
            Turn.id.label("turn_id"),
            Turn.sequence,
            Generation.id.label("generation_id"),
            Generation.outline,
            Generation.output_text,
        )
        .select_from(Turn)
        .join(Generation, Generation.id == Turn.selected_generation_id)
        .where(Turn.sequence > after, Turn.status == "active")
        .order_by(Turn.sequence)
    )
    if through is not None:
        stmt = stmt.where(Turn.sequence <= through)
    return list(db.execute(stmt))


def summary_input(root, rows, budget, batch=False):
    if not rows:
        return "", None, None
    header = prompt(root, "summary")
    # Each section starts with newlines, so its local estimate is additive.
    cost = providers.estimate_request(header + SUMMARY_FORMAT)
    characters = 0
    parts = []
    next_batch = None
    for row in rows:
        part = (
            f"\n\n第 {row.sequence} 轮\n剧情粗纲\n{row.outline}"
            f"\n选中正文\n{row.output_text}"
        )
        cost += providers.estimate_tokens(part)
        characters += len(row.output_text)
        parts.append(part)
        input_report = dict(
            turn_count=len(parts),
            start_sequence=rows[0].sequence,
            end_sequence=row.sequence,
            source_text_characters=characters,
            estimated_input_tokens=cost,
            input_budget=budget,
        )
        if cost <= budget:
            next_batch = input_report
    chosen = next_batch if batch else input_report
    task = header + "".join(parts[:chosen["turn_count"]]) + SUMMARY_FORMAT if chosen else ""
    return task, input_report, chosen


def prepare_summary(db, root, cfg, replace_id):
    previous = require(db, Checkpoint, replace_id) if replace_id else None
    if previous and previous.status != "valid":
        raise HTTPException(409, "请选择有效的总结重新生成")
    if previous:
        start = previous.start_sequence
        rows = summary_rows(db, start - 1, previous.covered_through_sequence)
    else:
        last, _ = progress(db)
        start = last + 1
        rows = summary_rows(db, last)
    if not rows:
        raise HTTPException(409, "当前没有待总结的有效轮次")
    task, _, report = summary_input(
        root, rows, cfg.summary_input_budget, batch=previous is None
    )
    if not report:
        _, first, _ = summary_input(root, rows[:1], cfg.summary_input_budget)
        raise HTTPException(
            422,
            f"第 {first['start_sequence']} 轮的完整总结输入估算为 "
            f"{first['estimated_input_tokens']} Token，超过预算 "
            f"{cfg.summary_input_budget} Token。请提高并保存总结输入预算。",
        )
    if report["estimated_input_tokens"] > cfg.summary_input_budget:
        raise HTTPException(
            422,
            f"此总结范围的完整输入估算为 {report['estimated_input_tokens']} Token，"
            f"超过预算 {cfg.summary_input_budget} Token。请提高并保存总结输入预算。",
        )
    rows = rows[:report["turn_count"]]
    source = json.dumps([[row.turn_id, row.generation_id] for row in rows])
    fingerprint = hashlib.sha256(source.encode()).hexdigest()
    if previous and previous.source_fingerprint != fingerprint:
        raise HTTPException(409, "总结来源已变更，请刷新总结历史后再试")
    return task, (start, rows[-1], source, fingerprint, report)


def save_summary(root, cfg, prepared, result, replace_id=None):
    start, end, source, fingerprint, report = prepared
    body = result.text
    report.update(
        model_name=cfg.summary_model,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        total_tokens=result.total_tokens,
        reasoning_tokens=result.reasoning_tokens,
    )
    identifier = uid()
    key = f"memory/drafts/{start:03}-{end.sequence:03}-{identifier}.md"
    cp = Checkpoint(
        id=identifier,
        start_sequence=start,
        covered_through_sequence=end.sequence,
        covered_through_turn_id=end.turn_id,
        source_versions=source,
        source_fingerprint=fingerprint,
        summary_content=body,
        input_report=report,
        draft_file=key if body.strip() else "",
    )
    path = None
    with locks[root]:
        try:
            with transaction(root) as db:
                if replace_id:
                    require(db, Checkpoint, replace_id).status = "superseded"
                else:
                    last, _ = progress(db)
                    rows = summary_rows(db, start - 1, end.sequence)
                    current = json.dumps([[row.turn_id, row.generation_id] for row in rows])
                    if last != start - 1 or current != source:
                        raise HTTPException(409, "总结范围或正文版本已变更")
                db.add(cp)
                if cp.draft_file:
                    path = file_path(root, key)
                    atomic_text(path, f"---\nsource_checkpoint: {identifier}\n---\n\n{body}\n")
            return cp
        except Exception:
            if path:
                path.unlink(missing_ok=True)
            raise


def summarize(root, replace_id=None):
    cfg = config()
    with locks[root]:
        with transaction(root) as db:
            task, prepared = prepare_summary(db, root, cfg, replace_id)
        result = providers.summarize(cfg, task)
        return save_summary(root, cfg, prepared, result, replace_id)


def run_auto_summary(root, cfg, task, prepared):
    try:
        result = providers.summarize(cfg, task)
        save_summary(root, cfg, prepared, result)
    except HTTPException as exc:
        debug = exc.debug if isinstance(exc, providers.ProviderError) else None
        return AutoSummaryResult("自动总结未完成：" + str(exc.detail), debug)
    except OSError:
        return AutoSummaryResult("自动总结文件写入失败，请检查数据目录后手动重试")
    except Exception:
        logger.exception("Automatic summary failed")
        return AutoSummaryResult("自动总结未完成，请手动重试")
    return AutoSummaryResult()


def auto_summary(root):
    cfg = config()
    with transaction(root) as db:
        job = auto_jobs.get(root)
        if not cfg.auto_summary or (job and not job.done()):
            return ""
        _, pending = progress(db)
        if pending < cfg.summary_interval:
            return ""
        try:
            task, prepared = prepare_summary(db, root, cfg, None)
        except HTTPException as exc:
            return "自动总结未完成：" + str(exc.detail)
        except OSError:
            return "自动总结输入读取失败，请检查项目目录后手动重试"
        auto_jobs[root] = summary_workers.submit(run_auto_summary, root, cfg, task, prepared)
    return ""


def rollback(db, root, target_id):
    target = require(db, Turn, target_id)
    if target.status != "active":
        raise HTTPException(409, "请选择有效轮次作为回滚目标")
    invalidate(db, root, target.sequence + 1)
    db.execute(
        update(Turn)
        .where(Turn.status.in_(["active", "pending"]), Turn.sequence > target.sequence)
        .values(status="archived")
    )
    return target
