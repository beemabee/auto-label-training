"""The worker: takes jobs from the queue one at a time, and watches over the process that runs each one.

`python -m alt` starts it when ALT_MODE=real, through `WorkerProcess`. It never loads an engine itself.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from sqlalchemy import select

from . import schemas as s
from .db import Database, JobRow
from .job_runner import JOB_LOCK
from .jobs import JobLost, claim, finish, owned, recover
from .processes import descendants, exit_with_parent, kill_all, start_module
from .storage import ProcessLock, Storage, empty_trash

WORKER_LOCK = "worker.lock"
IDLE_SECONDS = 0.3
WATCH_SECONDS = 0.5
CANCEL_GRACE_SECONDS = 10  # a job that ignores a cancel request for this long is killed
ANOTHER_WORKER = 3  # exit code


def wait_for_old_job(data_dir: Path) -> None:
    """A dead worker's job process stops by itself within a second or so. Do nothing until it has: starting a
    second job, or handing out the same one again, while it still writes or holds the GPU is what must not happen."""
    lock = ProcessLock(data_dir / JOB_LOCK)
    while not lock.acquire():
        time.sleep(0.1)
    lock.release()


def supervise(db: Database, job: JobRow, data_dir: Path) -> None:
    """Run the job in a new process and return when that process, and all it started, are gone."""
    process = start_module(
        "alt.job_runner",
        *("--data-dir", str(data_dir), "--job", job.id, "--attempt", str(job.attempt)),
        *("--parent-pid", str(os.getpid())),
    )
    helpers = {}
    asked_at: float | None = None
    killed = False
    while True:
        try:
            process.wait(WATCH_SECONDS)
            break
        except subprocess.TimeoutExpired:
            pass
        # Remember helpers while their parent lives. Once it is gone, the system no longer tells whose they were.
        helpers.update({p.pid: p for p in descendants(process.pid)})
        with db.read() as session:
            row = session.get(JobRow, job.id)
            stop = row is None or row.cancel_requested or row.attempt != job.attempt
        if stop and asked_at is None:
            asked_at = time.monotonic()
        if asked_at is not None and time.monotonic() - asked_at > CANCEL_GRACE_SECONDS and not killed:
            killed = True
            kill_all([*helpers.values()])
            process.kill()
    kill_all([p for p in helpers.values() if p.is_running()])
    settle(db, job, process.returncode)


def settle(db: Database, job: JobRow, code: int) -> None:
    """A process that crashed or was killed could not report its end, so do it here."""
    try:
        with db.write() as session:
            row = owned(session, job.id, job.attempt)
            if row.cancel_requested:
                finish(session, row, s.JobStatus.canceled, "Canceled")
            else:
                error = f"The job process ended unexpectedly (exit code {code}). The server window may say more."
                finish(session, row, s.JobStatus.failed, "Failed", error=error)
    except JobLost:
        pass  # the normal case: it has already ended, or its project was deleted


def work(data_dir: Path) -> int:
    lock = ProcessLock(data_dir / WORKER_LOCK)
    if not lock.acquire():
        print("Another AL&T worker already uses this data folder.", file=sys.stderr)
        return ANOTHER_WORKER
    wait_for_old_job(data_dir)
    db, storage = Database(data_dir / "alt.db"), Storage(data_dir)
    with db.write() as session:
        recover(session)
    while True:
        with db.read() as session:
            waiting = session.scalar(select(JobRow.id).where(JobRow.status == s.JobStatus.queued).limit(1))
        job = None
        if waiting:
            with db.write() as session:
                job = claim(session)
        if job is not None:
            supervise(db, job, data_dir)
        empty_trash(db, storage)
        if job is None:
            time.sleep(IDLE_SECONDS)


class WorkerProcess:
    """The server's side: starts the worker and starts it again if it dies."""

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.process: subprocess.Popen | None = None
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._keep_running, name="worker-watch", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _keep_running(self) -> None:
        delay = 0.5
        while not self._stopping.is_set():
            started = time.monotonic()
            self.process = start_module(
                "alt.worker", "--data-dir", str(self.data_dir), "--parent-pid", str(os.getpid())
            )
            while self.process.poll() is None and not self._stopping.wait(0.2):
                pass
            if self._stopping.is_set():
                break
            delay = 0.5 if time.monotonic() - started > 60 else min(delay * 2, 30)
            print(f"The worker stopped (exit code {self.process.returncode}). Starting it again.", file=sys.stderr)
            self._stopping.wait(delay)
        if self.process and self.process.poll() is None:
            kill_all(descendants(self.process.pid))
            self.process.kill()
            self.process.wait()

    def stop(self) -> None:
        """A running job is cut off. The next start settles it, exactly as after a crash."""
        self._stopping.set()
        if self._thread.is_alive():
            self._thread.join(timeout=15)


def main() -> int:
    parser = argparse.ArgumentParser(description="AL&T worker. Normally started by `python -m alt`.")
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--parent-pid", type=int)
    args = parser.parse_args()
    if args.parent_pid:
        exit_with_parent(args.parent_pid)
    return work(args.data_dir.resolve())


if __name__ == "__main__":
    sys.exit(main())
