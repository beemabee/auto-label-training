"""Database tables (SQLite). Files on disk are referenced by paths relative to data_dir.

The API process and the worker process share this database. Jobs are the queue:
the worker claims the oldest queued row, and appends to job_events, which the
API streams to the browser.
"""

from __future__ import annotations

import errno
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    URL,
    Connection,
    Engine,
    ForeignKey,
    Index,
    TypeDecorator,
    UniqueConstraint,
    create_engine,
    event,
    text,
)
from sqlalchemy import DateTime as SaDateTime
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from .service import Conflict

SCHEMA_VERSION = 2  # raise it, and add a migration, whenever a table changes


def new_id() -> str:
    return uuid.uuid4().hex


def now() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator[datetime]):
    """SQLite drops the timezone; put it back."""

    impl = SaDateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        return value.astimezone(UTC).replace(tzinfo=None) if value else None

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        return value.replace(tzinfo=UTC) if value else None


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UtcDateTime, dict[str, Any]: JSON, list[str]: JSON, list[float]: JSON}


def _fk(target: str) -> Any:
    return mapped_column(ForeignKey(target, ondelete="CASCADE"), index=True)


class ProjectRow(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    name: Mapped[str]
    description: Mapped[str] = mapped_column(default="")
    spec: Mapped[dict[str, Any]] = mapped_column(default=dict)  # ProjectSpec
    suggestions: Mapped[dict[str, Any] | None]  # latest SuggestionResult
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)


class AssetRow(Base):
    __tablename__ = "assets"
    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    project_id: Mapped[str] = _fk("projects.id")
    filename: Mapped[str]
    path: Mapped[str]
    kind: Mapped[str]
    size_bytes: Mapped[int]
    width: Mapped[int | None]
    height: Mapped[int | None]
    duration_s: Mapped[float | None]
    # Extraction is reserved per file, so two requests can never extract the same one.
    extract_job_id: Mapped[str | None]  # set while a queued or running job owns this file
    extracted_at: Mapped[datetime | None]
    extract_error: Mapped[str | None]  # why the last attempt gave no frames; the file can be tried again
    frames_path: Mapped[str | None]  # folder that holds this file's frames
    created_at: Mapped[datetime] = mapped_column(default=now)


class FrameRow(Base):
    __tablename__ = "frames"
    __table_args__ = (
        UniqueConstraint("project_id", "index"),
        Index("ix_frames_status", "project_id", "status", "is_seed"),
        Index("ix_frames_score", "project_id", "min_score"),
    )
    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    project_id: Mapped[str] = _fk("projects.id")
    asset_id: Mapped[str] = _fk("assets.id")
    index: Mapped[int]
    timestamp_s: Mapped[float | None]
    path: Mapped[str]
    width: Mapped[int]
    height: Mapped[int]
    phash: Mapped[str | None]  # 16 hex characters
    status: Mapped[str] = mapped_column(default="unlabeled")
    is_seed: Mapped[bool] = mapped_column(default=False)
    min_score: Mapped[float | None]  # kept in sync with annotations, for sorting
    revision: Mapped[int] = mapped_column(default=0)
    # A person saved these boxes. Unlike `status` this survives reopen, so engines never write here again.
    human_edited: Mapped[bool] = mapped_column(default=False)


class ClassRow(Base):
    __tablename__ = "classes"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    project_id: Mapped[str] = _fk("projects.id")
    position: Mapped[int]  # display order; training indexes are assigned per snapshot
    name: Mapped[str]
    description: Mapped[str] = mapped_column(default="")
    prompts: Mapped[list[str]] = mapped_column(default=list)
    color: Mapped[str]


class AnnotationRow(Base):
    __tablename__ = "annotations"
    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    frame_id: Mapped[str] = _fk("frames.id")
    class_id: Mapped[str] = _fk("classes.id")
    position: Mapped[int] = mapped_column(default=0)  # drawing order inside the frame
    x: Mapped[float]
    y: Mapped[float]
    w: Mapped[float]
    h: Mapped[float]
    source: Mapped[str]  # AnnotationSource
    score: Mapped[float | None]
    engine: Mapped[str | None]  # which engine or run produced an auto box
    created_at: Mapped[datetime] = mapped_column(default=now)


class JobRow(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_queue", "status", "created_at"),
        # One GPU, one job. The database itself refuses a second running row, whoever asks.
        Index("ux_jobs_one_running", "status", unique=True, sqlite_where=text("status = 'running'")),
    )
    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    project_id: Mapped[str] = _fk("projects.id")
    kind: Mapped[str]
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(default="queued")
    progress: Mapped[float] = mapped_column(default=0.0)
    message: Mapped[str] = mapped_column(default="")
    error: Mapped[str | None]
    result_id: Mapped[str | None]
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    attempt: Mapped[int] = mapped_column(default=0)  # raised on every claim; writes from an older attempt are refused
    created_at: Mapped[datetime] = mapped_column(default=now)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class JobEventRow(Base):
    __tablename__ = "job_events"
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    seq: Mapped[int] = mapped_column(primary_key=True)  # 1, 2, 3 ... per job
    payload: Mapped[dict[str, Any]]  # JobEvent


class CalibrationRow(Base):
    __tablename__ = "calibrations"
    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    project_id: Mapped[str] = _fk("projects.id")
    payload: Mapped[dict[str, Any]]  # Calibration
    basis: Mapped[dict[str, Any]] = mapped_column(default=dict)  # seed revisions and prompts it was measured with
    created_at: Mapped[datetime] = mapped_column(default=now)


class RunRow(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    project_id: Mapped[str] = _fk("projects.id")
    job_id: Mapped[str] = _fk("jobs.id")
    name: Mapped[str]
    config: Mapped[dict[str, Any]]  # TrainConfig
    split_counts: Mapped[dict[str, Any]] = mapped_column(default=dict)
    snapshot_path: Mapped[str | None]
    output_path: Mapped[str | None]
    report: Mapped[dict[str, Any] | None]  # RunReport
    previews: Mapped[dict[str, Any] | None]  # {"items": [FramePrediction]}, frozen with the snapshot
    created_at: Mapped[datetime] = mapped_column(default=now)


class PredictionRow(Base):
    __tablename__ = "predictions"
    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)
    run_id: Mapped[str] = _fk("runs.id")
    job_id: Mapped[str] = _fk("jobs.id")
    filename: Mapped[str]
    kind: Mapped[str]
    input_path: Mapped[str]
    output_path: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=now)


class TrashRow(Base):
    """A path to delete from disk. Written in the same transaction that makes the path unreachable, or before
    a file is created that nothing refers to yet. So a crash or a file Windows keeps open never leaks data.

    While `writer` is set, the path belongs to a live process and no cleaner may touch it. See storage.py."""

    __tablename__ = "trash"
    id: Mapped[str] = mapped_column(primary_key=True, default=new_id)  # random: SQLite hands out freed integers again
    path: Mapped[str]
    after: Mapped[datetime] = mapped_column(default=now, index=True)  # not before this moment
    writer: Mapped[str | None]  # the kind of process still making this file
    claim: Mapped[str | None]  # the one delete operation that may settle this row


@contextmanager
def disk_errors() -> Iterator[None]:
    """Turn a full disk into a message a person can act on, whether a file or the database hit it."""
    try:
        yield
    except (OSError, OperationalError) as exc:
        if isinstance(exc, OSError):
            full = exc.errno in (errno.ENOSPC, errno.EDQUOT) or getattr(exc, "winerror", None) in (39, 112)
        else:
            full = getattr(exc.orig, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL
        if full:
            raise Conflict("The disk is full. Free some space, then try again.") from exc
        raise


def _new_trash_ids(connection: Connection) -> None:
    """Version 1 to 2: ids that are never reused, and columns for who holds a path."""
    connection.exec_driver_sql("ALTER TABLE trash RENAME TO trash_v1")
    connection.exec_driver_sql("DROP INDEX ix_trash_after")
    Base.metadata.create_all(connection)
    connection.exec_driver_sql(
        "INSERT INTO trash (id, path, after) SELECT lower(hex(randomblob(16))), path, after FROM trash_v1"
    )
    connection.exec_driver_sql("DROP TABLE trash_v1")


def open_database(path: Path) -> Engine:
    """Create the tables if needed. Transactions are plain BEGIN, or BEGIN IMMEDIATE for `Database.write`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(path)), connect_args={"timeout": 30})

    @event.listens_for(engine, "connect")
    def _pragmas(connection: Any, _: Any) -> None:
        connection.isolation_level = None  # sqlite3 must not open transactions on its own; see _begin
        for pragma in ("foreign_keys=ON", "busy_timeout=30000", "journal_mode=WAL", "synchronous=NORMAL"):
            connection.execute(f"PRAGMA {pragma}")

    @event.listens_for(engine, "begin")
    def _begin(connection: Any) -> None:
        immediate = connection.get_execution_options().get("immediate", False)
        connection.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")

    # IMMEDIATE, so that an API and a worker starting together do not both try to create the tables.
    with engine.execution_options(immediate=True).begin() as connection:
        found = connection.exec_driver_sql("PRAGMA user_version").scalar_one()
        if found not in (0, 1, SCHEMA_VERSION):
            raise RuntimeError(f"{path} has schema version {found}, but this AL&T needs version {SCHEMA_VERSION}.")
        if found == 1:
            _new_trash_ids(connection)
        Base.metadata.create_all(connection)
        connection.exec_driver_sql(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return engine


class Database:
    """Short transactions only: never decode, copy files or run a model inside one."""

    def __init__(self, path: Path):
        self.engine = open_database(path)
        self._writer = self.engine.execution_options(immediate=True)

    @contextmanager
    def read(self) -> Iterator[Session]:
        """One consistent view of the data."""
        with Session(self.engine) as session:
            yield session

    @contextmanager
    def write(self) -> Iterator[Session]:
        """Takes the write lock up front, so what is checked inside is still true at commit."""
        with disk_errors(), Session(self._writer, expire_on_commit=False) as session, session.begin():
            yield session

    def close(self) -> None:
        self.engine.dispose()
