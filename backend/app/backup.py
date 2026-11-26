"""Offline backup. Stop both development and production services first."""

from datetime import datetime
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from uuid import uuid4
from .config import ROOT, config
from .storage import confined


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
                    archive.write(safe, "projects/" + file.relative_to(projects).as_posix())
        with ZipFile(pending) as archive:
            if archive.testzip():
                raise OSError("Backup integrity check failed")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    return path


if __name__ == "__main__":
    print(backup(config().projects, ROOT / "backups"))
