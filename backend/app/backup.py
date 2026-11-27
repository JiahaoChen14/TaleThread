"""Offline backup. Stop both development and production services first."""

from datetime import datetime
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from uuid import uuid4
import sqlite3
from tempfile import TemporaryDirectory
from .config import ROOT, config
from .storage import confined


def write_database(archive, source, member):
    from contextlib import closing
    from .character_state import file_key

    root = source.parent.parent
    with TemporaryDirectory() as tmp:
        copy = Path(tmp) / "novel.db"
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original, closing(sqlite3.connect(copy)) as db:
            original.backup(db)
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='character_profiles'").fetchone():
                for cid, key, filename in db.execute(
                    "SELECT id,file_key,path FROM character_profiles WHERE archived=0"
                ).fetchall():
                    path = confined(root, filename)
                    if path.is_file() and file_key(path) == key:
                        db.execute("UPDATE character_profiles SET file_key='' WHERE id=?", (cid,))
                db.commit()
        archive.write(copy, member)


def backup(projects: Path, destination: Path):
    if not projects.is_dir():
        raise ValueError("Project data directory does not exist")
    if destination.resolve().is_relative_to(projects.resolve()):
        raise ValueError("Backup directory must be outside the project data directory")
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / f"talethread-{datetime.now():%Y%m%d-%H%M%S}-{uuid4().hex[:6]}.zip"
    pending = path.with_suffix(".partial")
    try:
        with ZipFile(pending, "x", compression=ZIP_DEFLATED) as archive:
            for file in projects.rglob("*"):
                safe = confined(projects, *file.relative_to(projects).parts)
                if safe.is_file():
                    member = "projects/" + file.relative_to(projects).as_posix()
                    if safe.name == "novel.db" and safe.parent.name == "database":
                        write_database(archive, safe, member)
                    else:
                        archive.write(safe, member)
        with ZipFile(pending) as archive:
            if archive.testzip():
                raise OSError("Backup integrity check failed")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    return path


if __name__ == "__main__":
    print(backup(config().projects, ROOT / "backups"))
