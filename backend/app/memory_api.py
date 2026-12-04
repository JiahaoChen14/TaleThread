from typing import Literal
from uuid import uuid4
from fastapi import APIRouter, HTTPException, Query as Parameter
from pydantic import BaseModel, Field
from . import feedback, rag
from .api import ProjectPath, Outline
from .config import atomic_text
from .files import SETTING_PREFIXES, setting_terms
from .files import managed_path, tree, files, file_path, parse, read, revision
from .storage import REFLECTIONS, FeedbackAnalysis, confined, locks, transaction

router = APIRouter(prefix="/api")
DocType = Literal["events", "characters", "organizations", "locations", "world", "summaries"]


class FileInfo(BaseModel):
    path: str


class FileContent(FileInfo):
    content: str
    fingerprint: str
    notice: str = ""


class PutFile(BaseModel):
    content: str = Field(max_length=2000000)
    expected_hash: str | None = None


class Query(BaseModel):
    query: Outline
    document_type: DocType | None = None
    limit: int | None = Field(None, ge=1, le=100)
    entity: str | None = None
    entity_field: rag.EntityField | None = None


class IndexInfo(BaseModel):
    collection: str
    documents: int
    chunks: int
    indexed_at: str
    model: str
    provider: str = ""
    dimension: int = 0
    chunking_version: str = ""
    compatible: bool = False
    warnings: list[str] = Field(default_factory=list)


class Hit(BaseModel):
    memory_type: str
    line_index: int
    memory_id: str
    chunk_index: int
    part_index: int
    source_file: str
    document_type: str
    document_id: str
    entity_name: str
    content_hash: str
    text: str
    distance: float


@router.get("/memory/tree")
def file_tree(root: ProjectPath):
    feedback.backfill_reflections(root)
    return [{"path": key, "folder": folder} for key, folder in tree(root)]


@router.get("/memory/setting-keywords")
def setting_keywords(root: ProjectPath):
    options = []
    for key in sorted(files(root)):
        if key.startswith(SETTING_PREFIXES):
            meta, _ = parse(key, read(root, key))
            options.append({"path": key, "keywords": setting_terms(meta)})
    return options


@router.post("/memory/folders")
def create_folder(item: FileInfo, root: ProjectPath):
    with locks[root]:
        path = managed_path(root, item.path, folder=True)
        if path.exists():
            raise HTTPException(409, "目录已存在")
        try:
            path.mkdir(parents=True)
        except OSError as exc:
            raise HTTPException(409, "无法创建文件夹，请检查父目录与权限") from exc
        return item


@router.delete("/memory/folders/{key:path}")
def remove_folder(key: str, root: ProjectPath):
    with locks[root]:
        path = managed_path(root, key, folder=True)
        if not path.is_dir():
            raise HTTPException(404, "目录不存在")
        if any(path.iterdir()):
            raise HTTPException(409, "请先清空目录")
        path.rmdir()
        return FileInfo(path=key)


@router.patch("/memory/folders/{key:path}")
def rename_folder(key: str, item: FileInfo, root: ProjectPath):
    from sqlalchemy import select
    from .storage import Checkpoint, MemoryRevision

    # Hold the project lock through commit and compensate a failed database commit.
    with locks[root]:
        moved = False
        try:
            with transaction(root) as db:
                src = managed_path(root, key, folder=True)
                dst = managed_path(root, item.path, folder=True)
                if src.parent != dst.parent or dst.exists() or not src.is_dir():
                    raise HTTPException(409, "目录名称冲突或路径无效")
                for row in db.scalars(select(MemoryRevision)):
                    if row.path.startswith(key + "/"):
                        new_key = item.path + row.path[len(key) :]
                        if db.get(MemoryRevision, new_key):
                            raise HTTPException(409, "目标路径包含历史记录")
                        row.path = new_key
                from .storage import CharacterProfile
                for profile in db.scalars(select(CharacterProfile).where(~CharacterProfile.archived)):
                    if profile.path.startswith(key + '/'):
                        profile.path = item.path + profile.path[len(key):]
                if key.startswith("memory/drafts/"):
                    for checkpoint in db.scalars(select(Checkpoint)):
                        if checkpoint.draft_file.startswith(key + "/"):
                            checkpoint.draft_file = item.path + checkpoint.draft_file[len(key) :]
                if key.startswith(REFLECTIONS + "/"):
                    for analysis in db.scalars(select(FeedbackAnalysis).where(
                        FeedbackAnalysis.summary_file.startswith(key + "/", autoescape=True)
                    )):
                        analysis.summary_file = item.path + analysis.summary_file[len(key) :]
                db.flush()
                src.rename(dst)
                moved = True
        except Exception:
            if moved:
                dst.rename(src)
            raise
    return item


@router.get("/memory/files")
def listing(root: ProjectPath) -> list[FileInfo]:
    feedback.backfill_reflections(root)
    return [FileInfo(path=k) for k in files(root)]


@router.get("/memory/files/{file_id:path}")
def get_file(file_id: str, root: ProjectPath) -> FileContent:
    with transaction(root) as db:
        value = read(root, file_id)
        notice = ""
        try:
            meta, _ = parse(file_id, value)
        except HTTPException:
            notice = "YAML 格式需要修正，修正后可重新保存。"
        else:
            if meta.get("source_checkpoint"):
                if meta["source_checkpoint"] not in rag.valid_ids(db):
                    notice = "来源总结已过期，此内容已退出当前上下文与检索。"
            else:
                row = revision(db, file_id, value)
                if row and row.stale:
                    notice = "此文件属于旧时间线。请核对内容，确认仍适用后保存以重新启用。"
        return FileContent(
            path=file_id, content=value, fingerprint=rag.digest(value), notice=notice
        )


@router.put("/memory/files/{file_id:path}")
def put_file(file_id: str, item: PutFile, root: ProjectPath) -> FileContent:
    with locks[root]:
        path = file_path(root, file_id)
        if path.is_dir() or any(
            parent.is_file() for parent in path.parents if parent.is_relative_to(root)
        ):
            raise HTTPException(409, "文件与现有目录或父文件重名")
        current = rag.digest(read(root, file_id)) if path.exists() else ""
        if (current or item.expected_hash is not None) and item.expected_hash != current:
            raise HTTPException(409, "文件已发生变化，请重新打开后保存")
        if len(item.content.encode("utf-8")) > 4_000_000:
            raise HTTPException(413, "单个文件超过 4 MB")
        parse(file_id, item.content)
        from .character_state import PREFIX, file_key, sync
        from .storage import CharacterProfile
        from sqlalchemy import select
        with transaction(root) as db:
            profile = None
            if file_id.startswith(PREFIX):
                sync(db, root)
                profile = db.scalar(select(CharacterProfile).where(
                    CharacterProfile.path == file_id, ~CharacterProfile.archived))
            atomic_text(path, item.content)
            if profile:
                profile.file_key = file_key(path)
            revision(db, file_id, item.content, reaffirm=True)
        return get_file(file_id, root)


@router.patch("/memory/files/{file_id:path}")
def rename_character(file_id: str, item: FileInfo, root: ProjectPath):
    from .character_state import PREFIX, sync
    from .storage import MemoryRevision

    with locks[root]:
        src, dst = file_path(root, file_id), file_path(root, item.path)
        if not file_id.startswith(PREFIX) or src.parent != dst.parent or not src.is_file() or dst.exists():
            raise HTTPException(409, "人物文件路径无效或名称冲突")
        moved = False
        try:
            with transaction(root) as db:
                if db.get(MemoryRevision, item.path):
                    raise HTTPException(409, "目标文件名已有记忆修订记录")
                parse(item.path, read(root, file_id))
                row = db.get(MemoryRevision, file_id)
                if row:
                    row.path = item.path
                sync(db, root)
                src.rename(dst)
                moved = True
                sync(db, root)
        except Exception:
            if moved:
                dst.rename(src)
            raise
    return item


@router.delete("/memory/files/{file_id:path}")
def archive_file(file_id: str, root: ProjectPath) -> FileInfo:
    with locks[root]:
        path = file_path(root, file_id)
        if file_id.startswith("prompts/"):
            raise HTTPException(409, "固定提示词可编辑")
        if not path.is_file():
            raise HTTPException(404, "文件不存在")
        dst = confined(root, "archive", uuid4().hex, file_id)
        dst.parent.mkdir(parents=True, exist_ok=True)
        from sqlalchemy import update
        from .storage import CharacterProfile
        with transaction(root) as db:
            db.execute(update(CharacterProfile).where(CharacterProfile.path == file_id,
                       ~CharacterProfile.archived).values(archived=True))
            path.replace(dst)
            try:
                db.commit()
            except Exception:
                dst.replace(path)
                raise
        return FileInfo(path=dst.relative_to(root).as_posix())


@router.get("/rag/status")
def index_info(root: ProjectPath) -> IndexInfo:
    with locks[root]:
        state = rag.status(root)
        return {**state, "compatible": rag.compatible(state, rag.config(), rag.preferences(root))}


@router.post("/rag/check")
def check_index(root: ProjectPath) -> IndexInfo:
    with locks[root]:
        state = index_info(root)
        if state["compatible"] and state["chunks"]:
            vector = rag.embed(["维度检查"], rag.config())[0]
            state["compatible"] = len(vector) == state["dimension"]
        return state


@router.post("/rag/rebuild")
def rebuild(root: ProjectPath) -> IndexInfo:
    rag.rebuild(root)
    return index_info(root)


@router.post("/rag/search")
def search(item: Query, root: ProjectPath) -> list[Hit]:
    with transaction(root) as db:
        return rag.search(
            db,
            root,
            item.query,
            rag.valid_ids(db),
            item.document_type,
            item.limit,
            entity=item.entity,
            entity_field=item.entity_field,
        )


@router.get("/rag/settings")
def rag_settings(root: ProjectPath):
    return rag.preferences(root)


@router.put("/rag/settings")
def save_rag_settings(item: rag.RagSettings, root: ProjectPath):
    with locks[root]:
        atomic_text(confined(root, "rag-settings.json"), item.model_dump_json(indent=2))
    return item


class Preview(FileInfo):
    settings: rag.RagSettings | None = None


@router.post("/rag/preview")
def preview(item: Preview, root: ProjectPath):
    if not item.path.startswith(("memory/events/", "memory/summaries/")):
        raise HTTPException(422, "请选择历史事件或正式总结")
    _, body = parse(item.path, read(root, item.path))
    return list(rag.chunks(item.path, body, item.settings or rag.preferences(root)))


@router.post("/rag/query")
def playground(item: Query, root: ProjectPath):
    report = {"query": item.query, "embedded": False, "candidates": 0, "excluded": []}
    with transaction(root) as db:
        report["hits"] = rag.search(
            db,
            root,
            item.query,
            rag.valid_ids(db),
            item.document_type,
            item.limit,
            entity=item.entity,
            entity_field=item.entity_field,
            report=report,
        )
    return report


@router.get("/rag/chunks")
def chunk_page(
    root: ProjectPath,
    offset: int = Parameter(0, ge=0),
    limit: int = Parameter(25, ge=1, le=100),
    source: str = "",
    kind: str = "",
    chunk_id: str = "",
):
    return rag.browse(root, offset, limit, source, kind, chunk_id)


@router.get("/rag/metadata")
def metadata_stats(root: ProjectPath):
    from collections import Counter

    with locks[root]:
        state = rag.status(root)
        counts = Counter()
        if state["collection"]:
            collection = rag.client(root).get_collection(
                state["collection"], embedding_function=None
            )
            for offset in range(0, state["chunks"], 128):
                for meta in collection.get(offset=offset, limit=128, include=["metadatas"])[
                    "metadatas"
                ]:
                    counts.update(
                        (key, type(value).__name__)
                        for key, value in meta.items()
                        if not key.startswith("entity_") or key == "entity_name"
                    )
        return [
            {"field": key, "type": typ, "chunks": n} for (key, typ), n in sorted(counts.items())
        ]
