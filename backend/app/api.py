from pathlib import Path
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from . import writing
from .storage import Generation, Turn, require, transaction, workspace

router = APIRouter(prefix="/api")
ProjectPath = Annotated[Path, Depends(workspace)]
Outline = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100000)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000000)]


class Record(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TurnInfo(Record):
    id: str
    sequence: int
    outline: str
    selected_generation_id: str | None
    status: str
    created_at: str


class VersionInfo(Record):
    id: str
    turn_id: str
    version: int
    parent_id: str | None
    kind: str
    outline: str
    revision_prompt: str
    output_text: str
    context_snapshot: str
    context_report: dict | None = None
    model_name: str
    created_at: str


class Detail(TurnInfo):
    versions: list[VersionInfo]
    warning: str = ""
    debug_detail: dict | None = None


class Manuscript(BaseModel):
    text: str
    turn_count: int


class CreateTurn(BaseModel):
    outline: Outline


class BasedOn(BaseModel):
    expected_generation_id: str | None = None


class Generate(BasedOn):
    setting_files: list[str] = Field(default_factory=list)
    outline: Outline | None = None


class Rewrite(BasedOn):
    revision_prompt: Outline
    draft_text: Text | None = None


class Edit(BasedOn):
    output_text: Text


class SelectVersion(BaseModel):
    generation_id: str


def detail(db, turn):
    return Detail(**TurnInfo.model_validate(turn).model_dump(), versions=writing.versions(db, turn.id))


@router.post("/turns", status_code=201)
def create_turn(item: CreateTurn, root: ProjectPath) -> TurnInfo:
    with transaction(root) as db:
        t = Turn(outline=item.outline, sequence=writing.next_sequence(db))
        db.add(t)
        db.flush()
        return TurnInfo.model_validate(t)


@router.get("/history")
@router.get("/turns")
def turns(root: ProjectPath) -> list[TurnInfo]:
    with transaction(root) as db:
        return list(db.scalars(select(Turn).order_by(Turn.created_at.desc())))


@router.get("/turns/{turn_id}")
def turn_detail(turn_id: str, root: ProjectPath) -> Detail:
    with transaction(root) as db:
        return detail(db, require(db, Turn, turn_id))


@router.post("/turns/{turn_id}/archive")
def archive_pending_turn(turn_id: str, root: ProjectPath) -> TurnInfo:
    with transaction(root) as db:
        turn = require(db, Turn, turn_id)
        if turn.status == "pending":
            turn.status = "archived"
        elif turn.status != "archived":
            raise HTTPException(409, "只能单独归档待生成轮次")
        return TurnInfo.model_validate(turn)


@router.get("/manuscript")
def manuscript(root: ProjectPath) -> Manuscript:
    latest = (
        select(Generation.id)
        .where(Generation.turn_id == Turn.id)
        .order_by(Generation.version.desc())
        .limit(1)
        .correlate(Turn)
        .scalar_subquery()
    )
    with transaction(root) as db:
        parts = list(
            db.scalars(
                select(Generation.output_text)
                .select_from(Turn)
                .join(Generation, Generation.id == latest)
                .where(Turn.status == "active")
                .order_by(Turn.sequence)
            )
        )
    return Manuscript(text="\n\n".join(parts), turn_count=len(parts))


@router.get("/turns/{turn_id}/versions")
def version_list(turn_id: str, root: ProjectPath) -> list[VersionInfo]:
    with transaction(root) as db:
        require(db, Turn, turn_id)
        return writing.versions(db, turn_id)


def save(root, turn_id, kind, value, expected, draft_text=None, setting_files=()):
    from .history import auto_summary

    with transaction(root) as db:
        turn = require(db, Turn, turn_id)
        if expected is not None and expected != (turn.selected_generation_id or ""):
            raise HTTPException(409, "当前有效版本已更改，请重新打开该轮次再提交")
        first = turn.status == "pending"
        if draft_text is not None:
            parent = require(db, Generation, turn.selected_generation_id) if turn.selected_generation_id else None
            if parent and draft_text != parent.output_text:
                writing.append(db, root, turn, "edit", draft_text)
        writing.append(db, root, turn, kind, value, setting_files)
        result = detail(db, turn)
    if first:
        debug = {}
        result.warning = auto_summary(root, debug)
        result.debug_detail = debug or None
    return result


@router.post("/turns/{turn_id}/generate")
def generate(turn_id: str, item: Generate, root: ProjectPath) -> Detail:
    return save(root, turn_id, "generate", item.outline, item.expected_generation_id, setting_files=item.setting_files)


@router.post("/turns/{turn_id}/rewrite")
def rewrite(turn_id: str, item: Rewrite, root: ProjectPath) -> Detail:
    return save(root, turn_id, "rewrite", item.revision_prompt, item.expected_generation_id, item.draft_text)


@router.post("/turns/{turn_id}/edit")
def edit(turn_id: str, item: Edit, root: ProjectPath) -> Detail:
    return save(root, turn_id, "edit", item.output_text, item.expected_generation_id)


@router.post("/turns/{turn_id}/select-version")
def choose(turn_id: str, item: SelectVersion, root: ProjectPath) -> Detail:
    with transaction(root) as db:
        t = require(db, Turn, turn_id)
        writing.select_version(db, root, t, require(db, Generation, item.generation_id))
        return detail(db, t)
