import json
import re
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from threading import RLock
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import (JSON, CheckConstraint, ForeignKey, ForeignKeyConstraint, Index,
                        UniqueConstraint, create_engine, event, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from .config import ROOT, atomic_text, config

locks = defaultdict(RLock)
GROUPS = ("events", "characters", "organizations", "locations", "items", "world", "summaries", "drafts", "reflections")
FEEDBACK_UPDATE = "prompts/feedback_update.md"
RETIRED_FEEDBACK_PROMPTS = {"prompts/feedback.md", "prompts/feedback_observe.md", "prompts/feedback_integrate.md"}
FEEDBACK_PROMPTS = {FEEDBACK_UPDATE, *RETIRED_FEEDBACK_PROMPTS}
REFLECTIONS = "memory/reflections"


def now():
    return datetime.now(timezone.utc).isoformat()


def uid():
    return uuid4().hex


class Base(DeclarativeBase):
    pass


class Turn(Base):
    __tablename__ = "turns"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    sequence: Mapped[int]
    outline: Mapped[str]
    selected_generation_id: Mapped[str | None] = mapped_column(ForeignKey("generations.id"))
    status: Mapped[str] = mapped_column(default="pending")
    created_at: Mapped[str] = mapped_column(default=now)
    __table_args__ = (
        Index("active_sequence", "sequence", unique=True, sqlite_where=text("status='active'")),
    )


class Generation(Base):
    __tablename__ = "generations"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    turn_id: Mapped[str] = mapped_column(ForeignKey("turns.id"), index=True)
    version: Mapped[int]
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("generations.id"))
    kind: Mapped[str]
    outline: Mapped[str]
    revision_prompt: Mapped[str] = mapped_column(default="")
    output_text: Mapped[str]
    context_snapshot: Mapped[str]
    context_report: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    model_name: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=now)
    __table_args__ = (UniqueConstraint("turn_id", "version"),)


class AttributeDefinition(Base):
    __tablename__ = "attribute_definitions"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(unique=True)
    description: Mapped[str] = mapped_column(default="")
    sort_order: Mapped[int] = mapped_column(default=0)
    enabled: Mapped[bool] = mapped_column(default=True)


class CharacterProfile(Base):
    __tablename__ = "character_profiles"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    path: Mapped[str]
    file_key: Mapped[str]
    archived: Mapped[bool] = mapped_column(default=False)
    __table_args__ = (Index("live_character_path", "path", unique=True,
                            sqlite_where=text("archived=0")),)


class InitialAttribute(Base):
    __tablename__ = "character_initial_attributes"
    character_id: Mapped[str] = mapped_column(ForeignKey("character_profiles.id"), primary_key=True)
    attribute_id: Mapped[str] = mapped_column(ForeignKey("attribute_definitions.id"), primary_key=True)
    value: Mapped[object] = mapped_column(JSON)


class AttributeChange(Base):
    __tablename__ = "character_attribute_changes"
    __table_args__ = (
        ForeignKeyConstraint(['generation_id', 'turn_id'], ['generations.id', 'generations.turn_id']),
        CheckConstraint("operation IN ('DELTA','MULTIPLY','SET')"),
        CheckConstraint('operation_order >= 0'),
    )
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id"), primary_key=True)
    character_id: Mapped[str] = mapped_column(ForeignKey("character_profiles.id"), primary_key=True)
    attribute_id: Mapped[str] = mapped_column(ForeignKey("attribute_definitions.id"), primary_key=True)
    operation_order: Mapped[int] = mapped_column(primary_key=True)
    turn_id: Mapped[str] = mapped_column(ForeignKey("turns.id"), index=True)
    operation: Mapped[str]
    value: Mapped[object] = mapped_column(JSON)


class ItemDefinition(Base):
    __tablename__ = "item_definitions"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(unique=True)
    folder_path: Mapped[str] = mapped_column(server_default="")
    sort_order: Mapped[int] = mapped_column(default=0)
    enabled: Mapped[bool] = mapped_column(default=True)


class InitialItem(Base):
    __tablename__ = "inventory_initial_items"
    item_id: Mapped[str] = mapped_column(ForeignKey("item_definitions.id"), primary_key=True)
    quantity: Mapped[int | float] = mapped_column(JSON, default=0)
    description: Mapped[str] = mapped_column(default="")


class ItemChange(Base):
    __tablename__ = "inventory_item_changes"
    __table_args__ = (
        ForeignKeyConstraint(["generation_id", "turn_id"], ["generations.id", "generations.turn_id"]),
        CheckConstraint("operation IN ('SET_QUANTITY','DELTA_QUANTITY','SET_DESCRIPTION')"),
        CheckConstraint("operation_order >= 0"),
        Index("inventory_change_item", "item_id"),
    )
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id"), primary_key=True)
    item_id: Mapped[str] = mapped_column(ForeignKey("item_definitions.id"), primary_key=True)
    operation_order: Mapped[int] = mapped_column(primary_key=True)
    turn_id: Mapped[str] = mapped_column(ForeignKey("turns.id"), index=True)
    operation: Mapped[str]
    value: Mapped[object] = mapped_column(JSON)


class MemoryRevision(Base):
    __tablename__ = "memory_revisions"
    path: Mapped[str] = mapped_column(primary_key=True)
    content_hash: Mapped[str]
    through_sequence: Mapped[int]
    stale: Mapped[bool] = mapped_column(default=False)


class Checkpoint(Base):
    __tablename__ = "checkpoints"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    start_sequence: Mapped[int]
    covered_through_sequence: Mapped[int]
    covered_through_turn_id: Mapped[str] = mapped_column(ForeignKey("turns.id"))
    source_versions: Mapped[str]
    source_fingerprint: Mapped[str]
    summary_content: Mapped[str]
    input_report: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    draft_file: Mapped[str]
    status: Mapped[str] = mapped_column(default="valid")
    created_at: Mapped[str] = mapped_column(default=now)


class FeedbackSettings(Base):
    __tablename__ = "feedback_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool]


class WritingConstraintVersion(Base):
    __tablename__ = "writing_constraint_versions"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    version: Mapped[int] = mapped_column(unique=True)
    markdown: Mapped[str]
    source: Mapped[str]
    restored_from_id: Mapped[str | None] = mapped_column(ForeignKey("writing_constraint_versions.id"))
    active: Mapped[bool]
    created_at: Mapped[str] = mapped_column(default=now)
    __table_args__ = (
        Index("active_writing_constraints", "active", unique=True, sqlite_where=text("active=1")),
    )


class FeedbackAnalysis(Base):
    __tablename__ = "feedback_analyses"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    selection: Mapped[list] = mapped_column(JSON)
    diff_data: Mapped[dict] = mapped_column(JSON)
    raw_response: Mapped[str | None]
    proposed_markdown: Mapped[str | None]
    # Structured reports are retained for existing analysis records.
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    summary_file: Mapped[str | None]
    model_name: Mapped[str]
    usage: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    error: Mapped[str] = mapped_column(default="")
    status: Mapped[str] = mapped_column(server_default="legacy")
    source: Mapped[str] = mapped_column(server_default="legacy")
    base_version_id: Mapped[str | None] = mapped_column(ForeignKey("writing_constraint_versions.id"))
    constraint_version_id: Mapped[str | None] = mapped_column(ForeignKey("writing_constraint_versions.id"))
    reviewed_at: Mapped[str | None]
    created_at: Mapped[str] = mapped_column(default=now)

    @property
    def proposal(self):
        if self.proposed_markdown is not None:
            return self.proposed_markdown
        archived_update = (self.result or {}).get("integration")
        return archived_update.get("updated_constraints_markdown") if archived_update else None


class WritingExperience(Base):
    __tablename__ = "writing_experiences"
    id: Mapped[str] = mapped_column(primary_key=True, default=uid)
    title: Mapped[str]
    category: Mapped[str]
    rule: Mapped[str]
    applicability: Mapped[str]
    exceptions: Mapped[str]
    status: Mapped[str] = mapped_column(default="pending")
    priority: Mapped[int] = mapped_column(default=0)
    version: Mapped[int] = mapped_column(default=1)
    analysis_id: Mapped[str | None] = mapped_column(ForeignKey("feedback_analyses.id"), index=True)
    confidence: Mapped[str | None]
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[str] = mapped_column(default=now)
    updated_at: Mapped[str] = mapped_column(default=now)


def confined(root: Path, *parts: str):
    path = root.joinpath(*parts).resolve()
    if not path.is_relative_to(root.resolve()):
        raise HTTPException(400, "路径越过项目目录")
    return path


def project_path(project_id: str):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", project_id) or Path(project_id).is_reserved():
        raise HTTPException(422, "无效的项目标识")
    projects = config().projects
    path = confined(projects, project_id)
    if path != projects / project_id:
        raise HTTPException(400, "项目目录不能使用链接")
    return path


@lru_cache(maxsize=32)
def engine(path: Path):
    url = confined(path, "database", "novel.db")
    from sqlalchemy import URL

    eng = create_engine(
        URL.create("sqlite", database=str(url)), connect_args={"check_same_thread": False}
    )

    @event.listens_for(eng, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    with eng.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        Base.metadata.create_all(conn)
        conn.exec_driver_sql('CREATE UNIQUE INDEX IF NOT EXISTS generation_turn_pair ON generations(id, turn_id)')
        columns = conn.exec_driver_sql("PRAGMA table_info(generations)").mappings()
        if "context_report" not in {column["name"] for column in columns}:
            conn.exec_driver_sql("ALTER TABLE generations ADD COLUMN context_report JSON")
        columns = conn.exec_driver_sql("PRAGMA table_info(checkpoints)").mappings()
        if "input_report" not in {column["name"] for column in columns}:
            conn.exec_driver_sql("ALTER TABLE checkpoints ADD COLUMN input_report JSON")
        columns = conn.exec_driver_sql("PRAGMA table_info(feedback_analyses)").mappings()
        existing = {column["name"] for column in columns}
        for name, declaration in {
            "summary_file": "TEXT",
            "status": "TEXT NOT NULL DEFAULT 'legacy'",
            "source": "TEXT NOT NULL DEFAULT 'legacy'",
            "base_version_id": "TEXT REFERENCES writing_constraint_versions(id)",
            "constraint_version_id": "TEXT REFERENCES writing_constraint_versions(id)",
            "reviewed_at": "TEXT",
            "proposed_markdown": "TEXT",
        }.items():
            if name not in existing:
                conn.exec_driver_sql(f"ALTER TABLE feedback_analyses ADD COLUMN {name} {declaration}")
        columns = conn.exec_driver_sql("PRAGMA table_info(item_definitions)").mappings()
        if "folder_path" not in {column["name"] for column in columns}:
            conn.exec_driver_sql("ALTER TABLE item_definitions ADD COLUMN folder_path TEXT NOT NULL DEFAULT ''")
    return eng


def create_project(project_id, name, existing_ok=False):
    root = project_path(project_id)
    with locks[root]:
        manifest = confined(root, "project.json")
        if manifest.exists():
            if not existing_ok:
                raise HTTPException(409, "项目标识已存在")
            if all(
                confined(root, "prompts", name + ".md").exists()
                for name in ("system", "style", "generate", "rewrite", "summary")
            ):
                return
        for folder in [
            "database",
            "worldbook",
            "vector_db",
            "prompts",
            *["memory/" + k for k in GROUPS],
        ]:
            confined(root, folder).mkdir(parents=True, exist_ok=True)
        for src in (ROOT / "prompts").glob("*.md"):
            if f"prompts/{src.name}" in RETIRED_FEEDBACK_PROMPTS:
                continue  # Retain existing project copies of the retired template.
            dst = confined(root, "prompts", src.name)
            if not dst.exists():
                atomic_text(dst, src.read_text(encoding="utf-8"))
        engine(root)
        if not manifest.exists():
            atomic_text(manifest, json.dumps({"id": project_id, "name": name}, ensure_ascii=False))


def ensure_default():
    create_project("default", "我的小说", existing_ok=True)


def workspace(project_id: str = "default"):
    if project_id == "default":
        ensure_default()
    root = project_path(project_id)
    if not confined(root, "project.json").is_file():
        raise HTTPException(404, "项目不存在")
    with locks[root]:
        prompt = confined(root, FEEDBACK_UPDATE)
        if not prompt.exists():
            atomic_text(prompt, (ROOT / FEEDBACK_UPDATE).read_text(encoding="utf-8"))
    return root


@contextmanager
def transaction(root, *, write_lock=False):
    with locks[root], Session(engine(root), expire_on_commit=False) as db, db.begin():
        if write_lock:
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        yield db


def require(db, cls, identifier):
    item = db.get(cls, identifier)
    if item is None:
        raise HTTPException(404, "记录不存在")
    return item
