from pathlib import Path, PurePosixPath
import re
import hashlib
from sqlalchemy import func, select

import yaml
from fastapi import HTTPException
from .storage import GROUPS, REFLECTIONS, MemoryRevision, Turn, confined

ALLOWED = {"worldbook", "prompts"} | {"memory/" + group for group in GROUPS}
EXTENSIONS = {".md", ".yaml", ".yml"}
SETTING_PREFIXES = (
    "memory/world/",
    "memory/characters/",
    "memory/organizations/",
    "memory/locations/",
    "memory/items/",
    "worldbook/",
)


def setting_terms(meta):
    terms = []
    for field in ("keywords", "aliases"):
        values = meta.get(field, [])
        for value in values if isinstance(values, list) else [values]:
            if isinstance(value, str) and value.strip():
                terms.append(value.strip())
    return list(dict.fromkeys(terms))


def managed_path(root, key, folder=False):
    parts = key.split("/")
    if (
        len(parts) < 2
        or not any(key.startswith(base + "/") for base in ALLOWED)
        or any(
            p in {"", ".", ".."}
            or p.endswith((".", " "))
            or Path(p).is_reserved()
            or re.search(r'[\\:<>|?*"\x00-\x1f]', p)
            for p in parts
        )
        or (not folder and PurePosixPath(key).suffix.lower() not in EXTENSIONS)
    ):
        raise HTTPException(400, "请输入允许目录中的 Markdown 或 YAML 文件名")
    if folder and key in ALLOWED:
        raise HTTPException(400, "固定分类目录不可修改")
    path = root.joinpath(*parts)
    if path.resolve() != path:
        raise HTTPException(400, "目录中包含链接")
    return confined(root, *parts)


def file_path(root, key):
    return managed_path(root, key)


def tree(root):
    for base in sorted(ALLOWED):
        start = root / base
        if not start.is_dir() or start.resolve() != start:
            continue
        pending = [start]
        while pending:
            for path in sorted(pending.pop().iterdir()):
                if path.resolve() != path:
                    continue
                key = path.relative_to(root).as_posix()
                if path.is_dir():
                    yield key, True
                    pending.append(path)
                elif path.suffix.lower() in EXTENSIONS and path.is_file():
                    yield key, False


def files(root):
    return (key for key, folder in tree(root) if not folder)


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


MEMORY_LINE = re.compile(r"^- \[(事件|人物|关系|认知|世界|未解决|更正)\]\s*(\S.*)$")


def parse(key, content):
    meta, body = {}, content
    try:
        if key.lower().endswith((".yaml", ".yml")):
            if content.lstrip().startswith("- [") and any(
                MEMORY_LINE.fullmatch(line) for line in content.splitlines()
            ):
                return meta, body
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


def revision(db, key, content, reaffirm=False, *, record=True):
    if not key.startswith(
        (
            "memory/events/",
            "memory/summaries/",
            "memory/characters/",
            "memory/organizations/",
            "memory/locations/",
            "memory/items/",
        )
    ):
        return None
    hashed = hashlib.sha256(content.encode("utf-8")).hexdigest()
    row = db.get(MemoryRevision, key)
    if row and row.content_hash == hashed and not reaffirm:
        return row
    sequence = db.scalar(select(func.max(Turn.sequence)).where(Turn.status == "active")) or 0
    if not record:
        return MemoryRevision(path=key, content_hash=hashed, through_sequence=sequence, stale=False)
    if not row:
        row = MemoryRevision(path=key)
        db.add(row)
    row.content_hash, row.through_sequence, row.stale = hashed, sequence, False
    return row


def documents(db, root, valid_checkpoints, before=None, prefixes=None, full_text=False,
              *, unavailable=None, record_revisions=True, ignore_revision_cutoff=()):
    for key in files(root):
        if (prefixes and not key.startswith(prefixes)) or key.startswith(
            ("prompts/", "memory/drafts/", REFLECTIONS + "/")
        ):
            continue
        content = read(root, key)
        meta, body = parse(key, content)
        reason = ""
        if meta.get("source_checkpoint"):
            if meta["source_checkpoint"] not in valid_checkpoints:
                reason = "来源检查点已失效或尚未覆盖到本轮之前"
        else:
            row = revision(db, key, content, record=record_revisions)
            if row and row.stale:
                reason = "属于旧时间线，请在记忆页核对并保存"
            elif (row and before is not None and row.through_sequence >= before
                  and key not in ignore_revision_cutoff):
                reason = f"从第 {row.through_sequence + 1} 轮起可用"
        if reason:
            if unavailable is not None:
                unavailable[key] = reason
            continue
        yield key, meta, content if full_text else body, hashlib.sha256(
            content.encode("utf-8")
        ).hexdigest()


def prompt(root, name):
    return read(root, f"prompts/{name}.md")
