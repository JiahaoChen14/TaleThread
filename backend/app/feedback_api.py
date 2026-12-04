from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from . import feedback, writing_constraints as constraints
from .api import ProjectPath, Record
from .config import config
from .storage import FeedbackAnalysis, FeedbackSettings, WritingConstraintVersion, require, transaction

router = APIRouter(prefix="/api/feedback")


class Settings(BaseModel):
    enabled: bool


class Selection(BaseModel):
    turn_ids: list[str]
    author_note: str = Field(default="", max_length=2000)


class Confirmation(Selection):
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")


class BaseVersion(BaseModel):
    base_version_id: str | None


class DocumentEdit(BaseVersion):
    markdown: str = Field(max_length=constraints.MAX_MARKDOWN)


class Review(BaseModel):
    decision: Literal["confirm", "reject"]


class VersionInfo(Record):
    id: str
    version: int
    source: str
    restored_from_id: str | None
    active: bool
    created_at: str


class Version(VersionInfo):
    markdown: str


class ConstraintState(BaseModel):
    current: Version | None
    legacy_available: bool


class AnalysisInfo(Record):
    id: str
    selection: list[dict]
    model_name: str
    usage: dict | None
    error: str
    created_at: str
    status: str
    source: str
    base_version_id: str | None
    constraint_version_id: str | None
    reviewed_at: str | None


class Analysis(AnalysisInfo):
    diff_data: dict
    raw_response: str | None
    proposed_markdown: str | None = None
    archived_report: dict | None = None
    author_note: str = ""
    summary_file: str | None = None
    summary_text: str | None = None
    document_diff: str = ""
    stale: bool = False


def analysis_response(root, db, row):
    response = Analysis.model_validate(row)
    response.proposed_markdown = row.proposal
    response.archived_report = row.result
    response.author_note = row.diff_data.get("author_note", "")
    if response.proposed_markdown is not None:
        base = db.get(WritingConstraintVersion, row.base_version_id) if row.base_version_id else None
        response.document_diff = constraints.document_diff(
            base.markdown if base else "", response.proposed_markdown,
        )
    if row.status == "pending":
        current = constraints.current(db)
        response.stale = (current.id if current else None) != row.base_version_id
    if row.source == "legacy":
        return response.model_copy(update=feedback.reflection(root, row))
    return response


@router.get("/settings")
def settings(root: ProjectPath) -> Settings:
    with transaction(root) as db:
        return Settings(enabled=feedback.enabled(db))


@router.put("/settings")
def set_enabled(item: Settings, root: ProjectPath) -> Settings:
    with transaction(root, write_lock=True) as db:
        db.merge(FeedbackSettings(id=1, enabled=item.enabled))
    return item


@router.get("/turns")
def turns(root: ProjectPath):
    with transaction(root) as db:
        analyzed = {
            (item["turn_id"], item["target_generation_id"])
            for selection in db.scalars(select(FeedbackAnalysis.selection).where(
                or_(
                    FeedbackAnalysis.status.in_(("pending", "confirmed", "rejected", "no_change")),
                    (FeedbackAnalysis.status == "legacy") & FeedbackAnalysis.result.is_not(None),
                ),
            ))
            for item in selection
        }
        return [
            dict(
                feedback.turn_view(db, turn),
                analyzed=(turn.id, turn.selected_generation_id) in analyzed,
            )
            for turn in feedback.selected_turns(db)
        ]


@router.post("/preview")
def preview(item: Selection, root: ProjectPath):
    with transaction(root) as db:
        return feedback.preview(db, root, item.turn_ids, config(), item.author_note)[0]


@router.post("/analyses", status_code=201)
def analyze(item: Confirmation, root: ProjectPath) -> Analysis:
    row = feedback.analyze(root, item.turn_ids, item.fingerprint, item.author_note)
    with transaction(root) as db:
        return analysis_response(root, db, row)


@router.get("/analyses")
def analyses(root: ProjectPath) -> list[AnalysisInfo]:
    with transaction(root) as db:
        return list(db.execute(
            select(*(getattr(FeedbackAnalysis, name) for name in AnalysisInfo.model_fields))
            .order_by(FeedbackAnalysis.created_at.desc(), FeedbackAnalysis.id)
        ).mappings())


@router.get("/analyses/{identifier}")
def analysis(identifier: str, root: ProjectPath) -> Analysis:
    with feedback.reflection_transaction(root) as (db, save):
        row = require(db, FeedbackAnalysis, identifier)
        if row.source == "legacy":
            save(row)
        return analysis_response(root, db, row)


@router.post("/analyses/{identifier}/review")
def review(identifier: str, item: Review, root: ProjectPath) -> Analysis:
    with transaction(root, write_lock=True) as db:
        row = constraints.review(db, identifier, item.decision)
        return analysis_response(root, db, row)


@router.post("/constraints/import-legacy", status_code=201)
def import_legacy(root: ProjectPath) -> Analysis:
    with transaction(root, write_lock=True) as db:
        return analysis_response(root, db, constraints.import_legacy(db))


@router.get("/constraints")
def current_constraints(root: ProjectPath) -> ConstraintState:
    with transaction(root) as db:
        current = constraints.current(db)
        return ConstraintState(
            current=Version.model_validate(current) if current else None,
            legacy_available=not current and constraints.legacy_available(db),
        )


@router.put("/constraints", status_code=201)
def edit_constraints(item: DocumentEdit, root: ProjectPath) -> Version:
    with transaction(root, write_lock=True) as db:
        base = constraints.require_base(db, item.base_version_id)
        return constraints.publish(db, base, item.markdown, "manual")


@router.get("/constraints/versions")
def versions(root: ProjectPath) -> list[VersionInfo]:
    with transaction(root) as db:
        return list(db.execute(
            select(*(getattr(WritingConstraintVersion, name) for name in VersionInfo.model_fields))
            .order_by(WritingConstraintVersion.version.desc())
        ).mappings())


@router.get("/constraints/versions/{identifier}")
def version(identifier: str, root: ProjectPath) -> Version:
    with transaction(root) as db:
        return require(db, WritingConstraintVersion, identifier)


@router.post("/constraints/versions/{identifier}/restore", status_code=201)
def restore(identifier: str, item: BaseVersion, root: ProjectPath) -> Version:
    with transaction(root, write_lock=True) as db:
        base = constraints.require_base(db, item.base_version_id)
        target = require(db, WritingConstraintVersion, identifier)
        return constraints.publish(db, base, target.markdown, "restore", target.id)
