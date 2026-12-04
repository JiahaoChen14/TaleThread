from pathlib import Path
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from . import manuscript as novel_text, writing
from .config import config
from .context import checkpoints_before, setting_documents
from .context import DEFAULT_PROMPT_FILES
from .files import files
from .storage import FEEDBACK_PROMPTS, Generation, Turn, locks, require, transaction, workspace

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
    prompt_files: list[str] | None = None


class GenerationPrompt(BaseModel):
    path: str
    selected: bool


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


@router.get("/setting-files")
def setting_files(root: ProjectPath, turn_id: str | None = None) -> dict:
    with transaction(root) as db:
        turn = require(db, Turn, turn_id) if turn_id is not None else None
        sequence = turn.sequence if turn and turn.status != "pending" else writing.next_sequence(db)
        valid = checkpoints_before(db, sequence)
        unavailable: dict[str, str] = {}
        revision_cutoff = sequence if config().restrict_manual_settings_by_turn else None
        available = [
            {"path": key, "reason": ""}
            for key, *_ in setting_documents(
                db, root, valid, revision_cutoff, unavailable, record_revisions=False,
            )
        ]
        return {
            "sequence": sequence,
            "files": sorted(
                available + [{"path": key, "reason": reason} for key, reason in unavailable.items()],
                key=lambda item: item["path"],
            ),
        }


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
    try:
        with novel_text.current_file(root) as (path, turn_count):
            return Manuscript(text=path.read_bytes().decode("utf-8"), turn_count=turn_count)
    except OSError as exc:
        raise HTTPException(503, "无法同步或读取正文 TXT，请检查项目目录后重试") from exc


@router.get("/manuscript/download", response_class=Response)
def download_manuscript(root: ProjectPath) -> Response:
    try:
        with novel_text.current_file(root) as (path, _):
            return Response(
                path.read_bytes(), media_type="text/plain",
                headers={
                    "Content-Disposition": f'attachment; filename="{root.name}-{path.name}"',
                    "Cache-Control": "no-store",
                },
            )
    except OSError as exc:
        raise HTTPException(503, "无法同步或读取正文 TXT，请检查项目目录后重试") from exc


@router.get("/turns/{turn_id}/versions")
def version_list(turn_id: str, root: ProjectPath) -> list[VersionInfo]:
    with transaction(root) as db:
        require(db, Turn, turn_id)
        return writing.versions(db, turn_id)


@router.get("/generation-prompts")
def generation_prompts(root: ProjectPath) -> list[GenerationPrompt]:
    available = {
        path for path in files(root) if path.startswith("prompts/") and path.casefold() not in FEEDBACK_PROMPTS
    }
    paths = [path for path in DEFAULT_PROMPT_FILES if path in available]
    paths.extend(sorted(available.difference(DEFAULT_PROMPT_FILES)))
    return [
        GenerationPrompt(path=path, selected=path in DEFAULT_PROMPT_FILES) for path in paths
    ]


def save(root, turn_id, kind, value, expected, draft_text=None, setting_files=(), prompt_files=None):
    from .history import auto_summary

    summary_warning = ""
    with locks[root]:
        with transaction(root) as db:
            turn = require(db, Turn, turn_id)
            if expected is not None and expected != (turn.selected_generation_id or ""):
                raise HTTPException(409, "当前有效版本已更改，请重新打开该轮次再提交")
            starting_next_turn = kind == "generate" and turn.status == "pending"
        if starting_next_turn:
            summary_warning = auto_summary(root)
        with transaction(root) as db:
            turn = require(db, Turn, turn_id)
            if draft_text is not None:
                parent = require(db, Generation, turn.selected_generation_id) if turn.selected_generation_id else None
                if parent and draft_text != parent.output_text:
                    writing.append(db, root, turn, "edit", draft_text)
            writing.append(db, root, turn, kind, value, setting_files, prompt_files)
            result = detail(db, turn)
    result.warning = "\n".join(filter(None, (novel_text.sync_after_change(root), summary_warning)))
    return result


@router.post("/turns/{turn_id}/generate")
def generate(turn_id: str, item: Generate, root: ProjectPath) -> Detail:
    return save(
        root, turn_id, "generate", item.outline, item.expected_generation_id,
        setting_files=item.setting_files, prompt_files=item.prompt_files,
    )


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
