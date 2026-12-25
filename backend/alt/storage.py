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

import os
import shutil
import stat
from contextlib import suppress
from datetime import timedelta
from pathlib import Path

from sqlalchemy import CursorResult, delete, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from .db import Database, TrashRow, new_id, now
from .service import Conflict

KEEP_EXPORT = timedelta(hours=1)  # counted from when the archive was finished
RETRY_DELETE = timedelta(seconds=30)

# Who can hold a reservation. One process of each kind lives at a time, guarded by a ProcessLock.
SERVER = "server"
JOB = "job"


class Storage:
    def __init__(self, root: Path):
        self.root = root

    def path(self, relative: str) -> Path:
        return self.root / relative

    def project(self, project_id: str, *parts: str) -> str:
        return "/".join(("projects", project_id, *parts))

    def remove(self, relative: str) -> bool:
        """True only when it is certain that nothing is left. Otherwise try again later: Windows refuses while a
        reader has the file open, and a disk or its permissions can fail for a moment."""
        path = self.path(relative)
        if self.root / "projects" not in path.resolve().parents:
            raise ValueError(f"refusing to delete outside the data folder: {relative}")
        for _ in range(100):
            try:
                mode = path.lstat().st_mode  # not `exists`, which also says no when access is denied
            except FileNotFoundError:
                return True
            except OSError:
                return False
            try:
                if stat.S_ISDIR(mode):
                    shutil.rmtree(path)
                else:
                    path.unlink()
            except FileNotFoundError:
                continue  # another process is deleting the same folder; there may be more in it
            except OSError:
                return False
        return False


# New files. `reserve` before creating one, then `publish`, `expire` or `abandon`. A reservation has no time limit:
# a slow copy or a sleeping computer must not cost anyone a file. It ends when its writer says so, or when that
# process is known to be dead (`release`, called by whoever holds the lock the dead process had).


def reserve(session: Session, path: str, writer: str) -> None:
    session.add(TrashRow(path=path, writer=writer))


def publish(session: Session, path: str) -> None:
    """A row refers to the file from this transaction on. Fails when the file was given to the cleaner."""
    _held(session.execute(delete(TrashRow).where(TrashRow.path == path, TrashRow.writer.is_not(None))))


def expire(session: Session, path: str, keep_for: timedelta) -> None:
    """The file is complete, and is deleted `keep_for` from now."""
    mine = (TrashRow.path == path) & TrashRow.writer.is_not(None)
    _held(session.execute(update(TrashRow).where(mine).values(writer=None, after=now() + keep_for)))


def _held(result: CursorResult) -> None:
    if result.rowcount != 1:
        raise Conflict("The file was cleaned up before it was finished. Try again.")


def abandon(db: Database, storage: Storage, path: str) -> None:
    """Delete a reserved file that will not be used after all. Harmless when it was published."""
    with db.read() as session:
        mine = session.scalar(select(TrashRow.id).where(TrashRow.path == path, TrashRow.writer.is_not(None)))
    if mine is None:
        return
    gone = storage.remove(path)  # first, because it makes room when the disk is full
    row = TrashRow.id == mine
    with suppress(Conflict, OperationalError):  # then the reservation stays until the next start
        with db.write() as session:
            if gone:
                session.execute(delete(TrashRow).where(row))
            else:
                session.execute(update(TrashRow).where(row).values(writer=None, after=now() + RETRY_DELETE))


def release(session: Session, writer: str) -> None:
    """Hand everything these processes left behind to the cleaner. Only call this when none of them is alive."""
    session.execute(update(TrashRow).where(TrashRow.writer == writer).values(writer=None, after=now()))


# Deleting. Every delete operation has its own claim, and only settles rows that still carry it. A claim lasts
# RETRY_DELETE, so the rows of a cleaner that died are picked up again.


def discard(session: Session, *paths: str | None) -> str:
    """Queue paths for deletion, in the caller's transaction. Pass the result to `empty_trash` after it."""
    claim = new_id()
    session.add_all(TrashRow(path=path, claim=claim, after=now() + RETRY_DELETE) for path in paths if path)
    return claim


def empty_trash(db: Database, storage: Storage, claim: str | None = None) -> int:
    """Delete what was just discarded, or else everything due. Returns how many paths could not be deleted yet."""
    if claim is None:
        due = TrashRow.writer.is_(None) & (TrashRow.after <= now())
        with db.read() as session:  # the worker asks several times a second: only lock when there is work
            if session.scalar(select(TrashRow.id).where(due).limit(1)) is None:
                return 0
        claim = new_id()
        with db.write() as session:
            session.execute(update(TrashRow).where(due).values(claim=claim, after=now() + RETRY_DELETE))
    with db.read() as session:
        rows = session.execute(select(TrashRow.id, TrashRow.path).where(TrashRow.claim == claim)).all()
    if not rows:
        return 0
    gone, stuck = [], []
    for row_id, path in rows:
        (gone if storage.remove(path) else stuck).append(row_id)
    mine = TrashRow.claim == claim
    with db.write() as session:
        session.execute(delete(TrashRow).where(mine, TrashRow.id.in_(gone)))
        session.execute(update(TrashRow).where(mine, TrashRow.id.in_(stuck)).values(after=now() + RETRY_DELETE))
    return len(stuck)


def cancel_marker(data_dir: Path, job_id: str) -> Path:
    """Says the same as `jobs.cancel_requested` while the server is still trying to write that. A job process that
    hangs with SQLite's write lock blocks every write, and the worker has to hear of the request to end it.
    The folder is emptied when the server starts."""
    return data_dir / "tmp" / f"cancel-{job_id}"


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
