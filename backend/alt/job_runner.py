"""Runs one job, in its own process: `python -m alt.job_runner --data-dir D --job J --attempt N --parent-pid P`.

Started by worker.py with ids only and an absolute data folder. Everything else (database connection, engines,
callbacks) is built here, because Windows starts processes from scratch and cannot hand over open objects.
When this process ends, the system frees all of its memory, VRAM included.
"""

from __future__ import annotations

import argparse
import sys
import time
import traceback
from pathlib import Path

from . import schemas as s
from .db import Database, JobRow
from .engines import JobCanceled
from .jobs import JobFailed, JobLost, finish, job_context, owned
from .processes import exit_with_parent
from .service import ServiceError
from .storage import ProcessLock, Storage
from .tasks import TASKS, Task

JOB_LOCK = "job.lock"  # held as long as a job process lives, so a new worker can tell


def run(db: Database, storage: Storage, job_id: str, attempt: int) -> None:
    ctx = job_context(db, job_id, attempt)
    try:
        with db.read() as session:
            job = owned(session, job_id, attempt)
        outcome = TASKS[job.kind](Task(db, storage, job, ctx))
        with db.write() as session:
            row = owned(session, job_id, attempt)
            if row.cancel_requested:  # it came in time: whoever pressed Cancel should see `canceled`
                raise JobCanceled
            outcome.save(session)
            finish(session, row, s.JobStatus.succeeded, outcome.message, result_id=outcome.result_id)
    except JobLost:
        return
    except JobCanceled:
        _end(db, job_id, attempt, s.JobStatus.canceled, "Canceled")
    except (JobFailed, ServiceError) as exc:
        _end(db, job_id, attempt, s.JobStatus.failed, "Failed", str(exc))
    except Exception as exc:
        traceback.print_exc()
        _end(db, job_id, attempt, s.JobStatus.failed, "Failed", f"{type(exc).__name__}: {exc}")


def _end(db: Database, job_id: str, attempt: int, status: s.JobStatus, message: str, error: str | None = None) -> None:
    try:
        with db.write() as session:
            finish(session, owned(session, job_id, attempt), status, message, error=error)
    except JobLost:
        pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--job", required=True)
    parser.add_argument("--attempt", type=int, required=True)
    parser.add_argument("--parent-pid", type=int, required=True)
    args = parser.parse_args()
    lock = ProcessLock(args.data_dir / JOB_LOCK)
    while not lock.acquire():  # the process of the previous job is still closing
        time.sleep(0.05)
    exit_with_parent(args.parent_pid)
    db = Database(args.data_dir / "alt.db")
    run(db, Storage(args.data_dir), args.job, args.attempt)
    with db.read() as session:
        row = session.get(JobRow, args.job)
        settled = row is None or row.attempt != args.attempt or row.status != s.JobStatus.running
    db.close()
    return 0 if settled else 1


if __name__ == "__main__":
    sys.exit(main())
