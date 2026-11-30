from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select
from . import history, manuscript
from .api import ProjectPath, Record, TurnInfo
from .config import config
from .storage import Checkpoint, require, transaction

router = APIRouter(prefix="/api")


class Rollback(BaseModel):
    turn_id: str


class RollbackResult(TurnInfo):
    warning: str = ""


class SummaryInput(BaseModel):
    turn_count: int
    start_sequence: int
    end_sequence: int
    source_text_characters: int
    estimated_input_tokens: int
    input_budget: int


class SummaryUsage(SummaryInput):
    model_name: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    reasoning_tokens: int | None = None


class Summary(Record):
    id: str
    start_sequence: int
    covered_through_sequence: int
    covered_through_turn_id: str
    source_fingerprint: str
    source_versions: str
    summary_content: str
    input_report: SummaryUsage | None = None
    draft_file: str
    created_at: str
    status: str


class Progress(BaseModel):
    covered_through_sequence: int
    pending: int
    auto_summary: bool
    interval: int
    pending_input: SummaryInput | None
    next_batch: SummaryInput | None
    auto_running: bool = False
    auto_warning: str = ""
    auto_debug_detail: dict | None = None


@router.post("/history/rollback", response_model_exclude_defaults=True)
def rollback(item: Rollback, root: ProjectPath) -> RollbackResult:
    with transaction(root) as db:
        result = RollbackResult.model_validate(history.rollback(db, root, item.turn_id))
    result.warning = manuscript.sync_after_change(root)
    return result


@router.get("/summaries/status")
def status(root: ProjectPath) -> Progress:
    cfg = config()
    with transaction(root) as db:
        last, _ = history.progress(db)
        rows = history.summary_rows(db, last)
        _, pending_input, next_batch = history.summary_input(
            root, rows, cfg.summary_input_budget, batch=True
        )
        job = history.auto_jobs.get(root)
        running = job is not None and not job.done()
        result = job.result() if job is not None and not running else history.AutoSummaryResult()
        return Progress(
            covered_through_sequence=last,
            pending=len(rows),
            auto_summary=cfg.auto_summary,
            interval=cfg.summary_interval,
            pending_input=pending_input,
            next_batch=next_batch,
            auto_running=running,
            auto_warning=result.warning,
            auto_debug_detail=result.debug_detail,
        )


@router.get("/summaries")
def summaries(root: ProjectPath) -> list[Summary]:
    with transaction(root) as db:
        return list(db.scalars(select(Checkpoint).order_by(Checkpoint.created_at.desc())))


@router.post("/summaries/generate")
def summarize(root: ProjectPath) -> Summary:
    return history.summarize(root)


@router.post("/summaries/{identifier}/regenerate")
def regenerate(identifier: str, root: ProjectPath) -> Summary:
    return history.summarize(root, replace_id=identifier)


@router.get("/summaries/{identifier}")
def summary(identifier: str, root: ProjectPath) -> Summary:
    with transaction(root) as db:
        return require(db, Checkpoint, identifier)
