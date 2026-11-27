import hashlib
import json
from fastapi import HTTPException
from sqlalchemy import func, select, update
from . import providers
from .config import atomic_text, config
from .files import file_path, prompt
from .storage import Checkpoint, Generation, Turn, locks, require, transaction, uid
from .writing import invalidate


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


def summarize(root):
    path = None
    with locks[root]:
        try:
            with transaction(root) as db:
                last, pending = progress(db)
                if not pending:
                    raise HTTPException(409, "当前没有待总结的有效轮次")
                rows = list(
                    db.execute(
                        select(Turn, Generation)
                        .join(Generation, Generation.id == Turn.selected_generation_id)
                        .where(Turn.sequence > last, Turn.status == "active")
                        .order_by(Turn.sequence)
                    )
                )
                source = json.dumps([[t.id, g.id] for t, g in rows])
                task = (
                    prompt(root, "summary")
                    + "\n\n"
                    + "\n\n".join(
                        f"第 {t.sequence} 轮\n剧情粗纲\n{g.outline}\n选中正文\n{g.output_text}"
                        for t, g in rows
                    )
                )
                task += (
                    "\n\n输出格式：按故事顺序每行一条独立信息，以「- [类型] 」开头。"
                    "类型限事件、人物、关系、认知、世界、未解决、更正。没有新增信息时返回空内容。"
                    "省略标题、分析和评价。"
                )
                body = providers.summarize(config(), task)
                end = rows[-1][0]
                identifier = uid()
                key = f"memory/drafts/{last+1:03}-{end.sequence:03}-{identifier}.md"
                cp = Checkpoint(
                    id=identifier,
                    start_sequence=last + 1,
                    covered_through_sequence=end.sequence,
                    covered_through_turn_id=end.id,
                    source_versions=source,
                    source_fingerprint=hashlib.sha256(source.encode()).hexdigest(),
                    summary_content=body,
                    draft_file=key if body.strip() else "",
                )
                db.add(cp)
                db.flush()
                if not body.strip():
                    return cp
                path = file_path(root, key)
                atomic_text(path, f"---\nsource_checkpoint: {identifier}\n---\n\n{body}\n")
            return cp
        except Exception:
            if path:
                path.unlink(missing_ok=True)
            raise


def auto_summary(root, debug=None):
    cfg = config()
    if cfg.auto_summary:
        with locks[root]:
            with transaction(root) as db:
                _, pending = progress(db)
            if pending >= cfg.summary_interval:
                try:
                    summarize(root)
                except HTTPException as exc:
                    if debug is not None and isinstance(exc, providers.ProviderError):
                        debug.update(exc.debug)
                    return "自动总结未完成：" + str(exc.detail)
                except OSError:
                    return "自动总结文件写入失败，请检查数据目录后手动重试"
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
