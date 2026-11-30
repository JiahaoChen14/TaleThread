from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile

from sqlalchemy import select

from .storage import Generation, Turn, locks, transaction


FILENAME = "manuscript.txt"
logger = logging.getLogger(__name__)


@dataclass
class FileCache:
    generation_ids: tuple[str, ...] = ()
    file_state: tuple[int, int, int] | None = None


@lru_cache(maxsize=32)
def file_cache(root):
    return FileCache()


def file_state(path):
    if path.resolve() != path:
        raise OSError("Manuscript path cannot be a link")
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def write_file(path, parts):
    output = NamedTemporaryFile(
        "w", dir=path.parent, prefix=FILENAME + ".", suffix=".tmp",
        encoding="utf-8", newline="", delete=False,
    )
    temporary = Path(output.name)
    try:
        with output:
            for index, part in enumerate(parts):
                if index:
                    output.write("\n\n")
                output.write(part)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def current_file(root):
    """Keep the text file in sync with the latest saved generation of each active turn."""
    latest = (
        select(Generation.id)
        .where(Generation.turn_id == Turn.id)
        .order_by(Generation.version.desc())
        .limit(1)
        .correlate(Turn)
        .scalar_subquery()
    )
    active = (
        select(Generation.id)
        .select_from(Turn)
        .join(Generation, Generation.id == latest)
        .where(Turn.status == "active")
        .order_by(Turn.sequence)
    )
    path = root / FILENAME
    with locks[root]:
        with transaction(root) as db:
            ids = tuple(db.scalars(active))
            state = file_state(path)
            cache = file_cache(root)
            if state is None or cache.generation_ids != ids or cache.file_state != state:
                parts = active.with_only_columns(Generation.output_text).execution_options(yield_per=1)
                write_file(path, db.scalars(parts))
                cache.generation_ids, cache.file_state = ids, file_state(path)
        yield path, len(ids)


def sync_after_change(root):
    try:
        with current_file(root):
            pass
    except OSError:
        logger.exception("Could not update manuscript for %s", root.name)
        return "正文已保存，TXT 同步失败。打开全文预览可重试。"
    return ""
