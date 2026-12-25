"""Files under the data folder. Paths in the database are relative to it, with forward slashes.

    alt.db
    projects/<project_id>/assets/<asset_id>.<ext>
    projects/<project_id>/frames/<asset_id>-<random>/000001.jpg, 000001.thumb.jpg
    projects/<project_id>/snapshots/<run_id>/     see docs/DATASET_FORMAT.md
    projects/<project_id>/runs/<run_id>/          weights and logs
    projects/<project_id>/predictions/<id>.<ext>
    projects/<project_id>/exports/<id>.zip

Everything of a project sits in one folder, so deleting the project deletes all of it.
"""

from __future__ import annotations

import errno
import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .db import Database, TrashRow, now
from .service import Conflict

KEEP_UNFINISHED = timedelta(hours=1)  # how long a file nobody refers to yet is safe from the cleaner
RETRY_DELETE = timedelta(seconds=30)


class Storage:
    def __init__(self, root: Path):
        self.root = root

    def path(self, relative: str) -> Path:
        return self.root / relative

    def project(self, project_id: str, *parts: str) -> str:
        return "/".join(("projects", project_id, *parts))

    def remove(self, relative: str) -> bool:
        """True when nothing is left. Windows refuses while a reader has the file open: try again later."""
        path = self.path(relative)
        if self.root / "projects" not in path.resolve().parents:
            raise ValueError(f"refusing to delete outside the data folder: {relative}")
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        except FileNotFoundError:
            pass
        except OSError:
            return False
        return True


def discard(session: Session, *paths: str | None, after: datetime | None = None) -> None:
    """Queue paths for deletion, in the caller's transaction."""
    session.add_all(TrashRow(path=path, after=after or now()) for path in paths if path)


def keep(session: Session, *paths: str) -> None:
    """The opposite of `discard`: these files are now referred to by a row."""
    session.execute(delete(TrashRow).where(TrashRow.path.in_(paths)))


def empty_trash(db: Database, storage: Storage, only: list[str] | None = None) -> int:
    """Delete what is due. Returns how many paths could not be deleted yet."""
    with db.read() as session:
        query = select(TrashRow.id, TrashRow.path).where(TrashRow.after <= now())
        due = session.execute(query if only is None else query.where(TrashRow.path.in_(only))).all()
    if not due:
        return 0
    gone, stuck = [], []
    for row_id, path in due:
        (gone if storage.remove(path) else stuck).append(row_id)
    with db.write() as session:
        session.execute(delete(TrashRow).where(TrashRow.id.in_(gone)))
        session.execute(update(TrashRow).where(TrashRow.id.in_(stuck)).values(after=now() + RETRY_DELETE))
    return len(stuck)


@contextmanager
def disk_errors() -> Iterator[None]:
    """Turn a full disk into a message a person can act on."""
    try:
        yield
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT) or getattr(exc, "winerror", None) in (39, 112):
            raise Conflict("The disk is full. Free some space, then try again.") from exc
        raise


class ProcessLock:
    """A file only one process can hold. The system lets go of it when that process dies, however it dies.

    That makes it a better sign of life than a heartbeat, which also stops when the computer sleeps.
    """

    def __init__(self, path: Path):
        self.path = path
        self._file = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        file = self.path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            file.close()
            return False
        self._file = file
        return True

    def release(self) -> None:
        if self._file:
            self._file.close()
            self._file = None
