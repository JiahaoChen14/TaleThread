from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select
from . import history
from .api import ProjectPath, Record, TurnInfo
from .config import config
from .storage import Checkpoint, require, transaction

router = APIRouter(prefix="/api")


class Rollback(BaseModel):
    turn_id: str


class Summary(Record):
    id: str
    start_sequence: int
    covered_through_sequence: int
    covered_through_turn_id: str
    source_fingerprint: str
    source_versions: str
    summary_content: str
    draft_file: str
    created_at: str
    status: str


class Progress(BaseModel):
    covered_through_sequence: int
    pending: int
    auto_summary: bool
    interval: int


@router.post("/history/rollback")
def rollback(item: Rollback, root: ProjectPath) -> TurnInfo:
    with transaction(root) as db:
        return history.rollback(db, root, item.turn_id)


@router.get("/summaries/status")
def status(root: ProjectPath) -> Progress:
    cfg = config()
    with transaction(root) as db:
        last, pending = history.progress(db)
        return Progress(
            covered_through_sequence=last,
            pending=pending,
            auto_summary=cfg.auto_summary,
            interval=cfg.summary_interval,
        )


@router.get("/summaries")
def summaries(root: ProjectPath) -> list[Summary]:
    with transaction(root) as db:
        return list(db.scalars(select(Checkpoint).order_by(Checkpoint.created_at.desc())))


@router.post("/summaries/generate")
def summarize(root: ProjectPath) -> Summary:
    return history.summarize(root)


@router.get("/summaries/{identifier}")
def summary(identifier: str, root: ProjectPath) -> Summary:
    with transaction(root) as db:
        return require(db, Checkpoint, identifier)
