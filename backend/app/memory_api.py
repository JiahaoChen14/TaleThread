from typing import Literal
from uuid import uuid4
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from . import rag
from .api import ProjectPath, Outline
from .config import atomic_text
from .files import files, file_path, parse, read, revision
from .storage import confined, locks, transaction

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
    limit: int = Field(5, ge=1, le=30)


class IndexInfo(BaseModel):
    collection: str
    documents: int
    chunks: int
    indexed_at: str
    model: str


class Hit(BaseModel):
    source_file: str
    document_type: str
    document_id: str
    entity_name: str
    content_hash: str
    text: str
    distance: float


@router.get("/memory/files")
def listing(root: ProjectPath) -> list[FileInfo]:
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
        return FileContent(path=file_id, content=value, fingerprint=rag.digest(value), notice=notice)


@router.put("/memory/files/{file_id:path}")
def put_file(file_id: str, item: PutFile, root: ProjectPath) -> FileContent:
    with locks[root]:
        path = file_path(root, file_id)
        current = rag.digest(read(root, file_id)) if path.exists() else ""
        if item.expected_hash is not None and item.expected_hash != current:
            raise HTTPException(409, "文件已发生变化，请重新打开后保存")
        if len(item.content.encode("utf-8")) > 4_000_000:
            raise HTTPException(413, "单个文件超过 4 MB")
        parse(file_id, item.content)
        atomic_text(path, item.content)
        with transaction(root) as db:
            revision(db, file_id, item.content, reaffirm=True)
        return get_file(file_id, root)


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
        path.replace(dst)
        return FileInfo(path=dst.relative_to(root).as_posix())


@router.get("/rag/status")
def index_info(root: ProjectPath) -> IndexInfo:
    return rag.status(root)


@router.post("/rag/rebuild")
def rebuild(root: ProjectPath) -> IndexInfo:
    return rag.rebuild(root)


@router.post("/rag/search")
def search(item: Query, root: ProjectPath) -> list[Hit]:
    with transaction(root) as db:
        return rag.search(db, root, item.query, rag.valid_ids(db), item.document_type, item.limit)
