"""Database tables (SQLite). Files on disk are referenced by paths relative to data_dir.

The API process and the worker process share this database. Jobs are the queue:
the worker claims the oldest queued row, and appends to job_events, which the
API streams to the browser.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, Engine, ForeignKey, Index, TypeDecorator, UniqueConstraint, create_engine, event
from sqlalchemy import DateTime as SaDateTime
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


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
    created_at: Mapped[datetime] = mapped_column(default=now)


class FrameRow(Base):
    __tablename__ = "frames"
    __table_args__ = (
        UniqueConstraint("project_id", "index"),
        Index("ix_frames_status", "project_id", "status"),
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
    __table_args__ = (Index("ix_jobs_queue", "status", "created_at"),)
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


def open_database(path: Path) -> Engine:
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{path}")

    @event.listens_for(engine, "connect")
    def _pragmas(connection: Any, _: Any) -> None:
        for pragma in ("foreign_keys=ON", "journal_mode=WAL", "busy_timeout=5000"):
            connection.execute(f"PRAGMA {pragma}")

    Base.metadata.create_all(engine)
    return engine
