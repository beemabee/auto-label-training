"""The job queue: every change of a job's state goes through here.

States: queued -> running -> succeeded | failed | canceled, plus running -> queued when a worker died.
Functions take an open `Database.write` session, so a state change and its event are saved together.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from . import schemas as s
from .db import AssetRow, Database, JobEventRow, JobRow, now
from .engines import JobCanceled, JobContext
from .service import Conflict
from .storage import JOB, release

FINISHED = (s.JobStatus.succeeded, s.JobStatus.failed, s.JobStatus.canceled)
ACTIVE = (s.JobStatus.queued, s.JobStatus.running)
MAX_ATTEMPTS = 3
EVENT_SECONDS = 0.5  # at most this often a progress event
CANCEL_CHECK_SECONDS = 0.25

OLDEST_FIRST = (JobRow.created_at, text("jobs.rowid"))
NEWEST_FIRST = (JobRow.created_at.desc(), text("jobs.rowid DESC"))


class JobLost(Exception):
    """This process no longer owns the job: it was deleted, or another attempt took over. Stop without writing."""


class JobFailed(Exception):
    """An expected failure. The message is shown to the user as it is."""


def to_schema(row: JobRow) -> s.Job:
    return s.Job(
        id=row.id, project_id=row.project_id, kind=s.JobKind(row.kind), status=s.JobStatus(row.status),
        progress=row.progress, message=row.message, error=row.error, result_id=row.result_id,
        created_at=row.created_at, started_at=row.started_at, finished_at=row.finished_at,
    )  # fmt: skip


def emit(
    session: Session, job: JobRow, kind: Literal["progress", "metric", "end"], metric: s.EpochMetric | None = None
) -> None:
    last = session.scalar(select(func.max(JobEventRow.seq)).where(JobEventRow.job_id == job.id)) or 0
    event = s.JobEvent(
        seq=last + 1, type=kind, at=now(), status=s.JobStatus(job.status), progress=job.progress,
        message=job.message, metric=metric,
    )  # fmt: skip
    session.add(JobEventRow(job_id=job.id, seq=last + 1, payload=event.model_dump(mode="json")))
    session.flush()


def enqueue(session: Session, project_id: str, kind: s.JobKind, params: dict[str, Any]) -> JobRow:
    job = JobRow(project_id=project_id, kind=kind.value, params=params, message="Waiting in the queue")
    session.add(job)
    session.flush()
    emit(session, job, "progress")
    return job


def claim(session: Session) -> JobRow | None:
    """Take the oldest queued job, unless one is running anywhere."""
    if session.scalar(select(JobRow.id).where(JobRow.status == s.JobStatus.running)):
        return None
    job = session.scalar(select(JobRow).where(JobRow.status == s.JobStatus.queued).order_by(*OLDEST_FIRST).limit(1))
    if job is None:
        return None
    job.status = s.JobStatus.running.value
    job.attempt += 1
    job.started_at = now()
    job.message = "Starting"
    emit(session, job, "progress")
    return job


def owned(session: Session, job_id: str, attempt: int) -> JobRow:
    """The fence. Every write a job makes starts with this, in the same transaction."""
    job = session.get(JobRow, job_id)
    if job is None or job.attempt != attempt or job.status != s.JobStatus.running:
        raise JobLost(job_id)
    return job


def publishing(session: Session, job_id: str, attempt: int) -> JobRow:
    """The fence for results a person will see. `ctx.check()` may be a moment behind; this looks at the row, and
    the write lock keeps a new request out until the commit."""
    job = owned(session, job_id, attempt)
    if job.cancel_requested:
        raise JobCanceled
    return job


def finish(
    session: Session,
    job: JobRow,
    status: s.JobStatus,
    message: str,
    *,
    error: str | None = None,
    result_id: str | None = None,
) -> None:
    """Final status, result and the only `end` event, together. Also gives back files the job had reserved."""
    if job.status in FINISHED:
        raise JobLost(job.id)
    job.status, job.message, job.error, job.result_id = status.value, message, error, result_id
    job.finished_at = now()
    if status == s.JobStatus.succeeded:
        job.progress = 1.0
    session.execute(update(AssetRow).where(AssetRow.extract_job_id == job.id).values(extract_job_id=None))
    emit(session, job, "end")


def cancel(session: Session, job: JobRow) -> None:
    """A queued job ends now. A running one is asked to stop, and ends when its process does."""
    if job.status in FINISHED:
        raise Conflict("This job has already finished")
    if job.status == s.JobStatus.queued:
        finish(session, job, s.JobStatus.canceled, "Canceled")
    elif not job.cancel_requested:
        job.cancel_requested = True
        job.message = "Canceling"
        emit(session, job, "progress")


def recover(session: Session) -> int:
    """Settle jobs left `running` by a worker that died. Only call this when no job process is alive.

    Most jobs can simply start again: they publish their results in one step or skip what is done. Training is
    not restarted by itself, because it can take hours and the user may not want that when opening the app.
    """
    release(session, JOB)
    left = session.scalars(select(JobRow).where(JobRow.status == s.JobStatus.running)).all()
    for job in left:
        if job.cancel_requested:
            finish(session, job, s.JobStatus.canceled, "Canceled")
        elif job.kind == s.JobKind.train:
            finish(
                session, job, s.JobStatus.failed, "Interrupted", error="AL&T stopped during training. Start it again."
            )
        elif job.attempt >= MAX_ATTEMPTS:
            reason = f"AL&T stopped {job.attempt} times while this job was running, so it is not tried again."
            finish(session, job, s.JobStatus.failed, "Interrupted", error=reason)
        else:
            job.status, job.progress, job.started_at = s.JobStatus.queued.value, 0.0, None
            job.message = "Interrupted, waiting to start again"
            emit(session, job, "progress")
    return len(left)


def events(session: Session, job: JobRow, after_seq: int) -> list[s.JobEvent]:
    query = select(JobEventRow.payload).where(JobEventRow.job_id == job.id).order_by(JobEventRow.seq)
    found = session.scalars(query.where(JobEventRow.seq > after_seq)).all()
    if not found and job.status in FINISHED:
        # The client already has `end` and asks again, as EventSource does after a reconnect. The stream only
        # closes after sending an `end`, so repeat it instead of leaving the client polling forever.
        found = session.scalars(query.order_by(None).order_by(JobEventRow.seq.desc()).limit(1)).all()
    return [s.JobEvent.model_validate(payload) for payload in found]


def job_context(db: Database, job_id: str, attempt: int) -> JobContext:
    """Connects an engine's reports to the database. Built inside the job's own process."""
    last_event = last_check = 0.0
    canceled = False

    def on_progress(fraction: float, message: str) -> None:
        nonlocal last_event
        if last_event and time.monotonic() - last_event < EVENT_SECONDS:
            return
        with db.write() as session:
            job = owned(session, job_id, attempt)
            job.progress = fraction
            if not job.cancel_requested:
                job.message = message or job.message
            emit(session, job, "progress")
        last_event = time.monotonic()

    def on_metric(metric: s.EpochMetric) -> None:
        with db.write() as session:
            emit(session, owned(session, job_id, attempt), "metric", metric)

    def is_canceled() -> bool:
        nonlocal last_check, canceled
        if not canceled and time.monotonic() - last_check >= CANCEL_CHECK_SECONDS:
            with db.read() as session:
                canceled = owned(session, job_id, attempt).cancel_requested
            last_check = time.monotonic()
        return canceled

    return JobContext(on_progress, on_metric, is_canceled)
