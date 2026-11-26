from pathlib import Path, PurePosixPath
import re
import hashlib
from sqlalchemy import func, select

import yaml
from fastapi import HTTPException
from .storage import GROUPS, MemoryRevision, Turn, confined

ALLOWED = {"worldbook", "prompts"} | {"memory/" + group for group in GROUPS}
EXTENSIONS = {".md", ".yaml", ".yml"}


def file_path(root, key):
    parts = key.split("/")
    if (
        len(parts) < 2
        or "/".join(parts[:-1]) not in ALLOWED
        or any(
            p in {"", ".", ".."}
            or p.endswith((".", " "))
            or Path(p).is_reserved()
            or re.search(r'[\\:<>|?*"\x00-\x1f]', p)
            for p in parts
        )
        or PurePosixPath(key).suffix.lower() not in EXTENSIONS
    ):
        raise HTTPException(400, "请输入允许目录中的 Markdown 或 YAML 文件名")
    return confined(root, *parts)


def files(root):
    for folder in sorted(ALLOWED):
        for path in sorted(confined(root, folder).iterdir()):
            if path.suffix.lower() in EXTENSIONS and path.is_file():
                key = folder + "/" + path.name
                file_path(root, key)
                yield key


def read(root, key):
    path = file_path(root, key)
    if not path.is_file():
        raise HTTPException(404, "文件不存在")
    if path.stat().st_size > 4_000_000:
        raise HTTPException(413, "单个文件超过 4 MB")
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(422, f"请使用 UTF-8 保存 {key}") from None


def parse(key, content):
    meta, body = {}, content
    try:
        if key.endswith((".yaml", ".yml")):
            obj = yaml.safe_load(content)
            meta = obj if isinstance(obj, dict) else {}
        elif content.startswith("---\n"):
            header, sep, body = content[4:].partition("\n---\n")
            if not sep:
                raise ValueError()
            meta = yaml.safe_load(header) or {}
        if not isinstance(meta, dict):
            raise ValueError()
        if "source_checkpoint" in meta and not isinstance(meta["source_checkpoint"], str):
            raise ValueError()
    except (yaml.YAMLError, ValueError):
        raise HTTPException(422, f"YAML 格式有误：{key}") from None
    return meta, body


def revision(db, key, content, reaffirm=False):
    if not key.startswith(
        (
            "memory/events/",
            "memory/summaries/",
            "memory/characters/",
            "memory/organizations/",
            "memory/locations/",
        )
    ):
        return None
    hashed = hashlib.sha256(content.encode("utf-8")).hexdigest()
    row = db.get(MemoryRevision, key)
    if row and row.content_hash == hashed and not reaffirm:
        return row
    sequence = db.scalar(select(func.max(Turn.sequence)).where(Turn.status == "active")) or 0
    if not row:
        row = MemoryRevision(path=key)
        db.add(row)
    row.content_hash, row.through_sequence, row.stale = hashed, sequence, False
    return row


def documents(db, root, valid_checkpoints, before=None):
    for key in files(root):
        if key.startswith(("prompts/", "memory/drafts/")):
            continue
        content = read(root, key)
        meta, body = parse(key, content)
        if meta.get("source_checkpoint") and meta["source_checkpoint"] not in valid_checkpoints:
            continue
        if not meta.get("source_checkpoint"):
            row = revision(db, key, content)
            if row and (row.stale or (before is not None and row.through_sequence >= before)):
                continue
        yield key, meta, body, hashlib.sha256(content.encode("utf-8")).hexdigest()


def prompt(root, name):
    return read(root, f"prompts/{name}.md")
