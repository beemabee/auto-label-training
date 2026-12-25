"""The Service on SQLite and disk (ALT_MODE=real). Heavy work goes to the queue; see jobs.py and worker.py.

Every change reads what it depends on inside the same `db.write()` transaction, so two browser tabs, or the
browser and the worker, cannot slip in between.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO, Literal

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import engine_registry, media
from . import jobs as q
from . import schemas as s
from .catalog import COLORS, IMAGE_SUFFIXES, MODELS, VIDEO_SUFFIXES, recommend_model
from .dataset import annotation, select_frames, split_items, trainable, write_export, write_snapshot
from .db import (
    AnnotationRow,
    AssetRow,
    CalibrationRow,
    ClassRow,
    Database,
    FrameRow,
    JobEventRow,
    JobRow,
    PredictionRow,
    ProjectRow,
    RunRow,
    disk_errors,
    new_id,
)
from .engine_registry import SIMULATED
from .rules import after_review, check_saved_items, display_name, merged_source
from .service import Conflict, Invalid, NotFound
from .storage import (
    KEEP_EXPORT,
    SERVER,
    ProcessLock,
    Storage,
    abandon,
    cancel_marker,
    discard,
    empty_trash,
    expire,
    publish,
    release,
    reserve,
)
from .tasks import calibration_basis, open_to_engine, still_calibrated
from .worker import WorkerProcess

SERVER_LOCK = "server.lock"
STOP_JOB_SECONDS = 20  # longer than the worker's own patience before it kills a job
ACTIVE_LOOP_THRESHOLD = 0.4
GPU_CACHE_SECONDS = 5


class RealService:
    def __init__(self, data_dir: Path, run_worker: bool = True):
        self.storage = Storage(data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = ProcessLock(data_dir / SERVER_LOCK)
        if not self._lock.acquire():
            raise RuntimeError(f"AL&T is already running with the data folder {data_dir}.")
        self.db = Database(data_dir / "alt.db")
        with self.db.write() as session:
            release(session, SERVER)  # holding the lock proves that every earlier server is gone
        # Uploads are first received in a temporary file. Large videos belong on the data disk, not on C:.
        uploads = data_dir / "tmp"
        shutil.rmtree(uploads, ignore_errors=True)
        uploads.mkdir(exist_ok=True)
        self._old_tempdir, tempfile.tempdir = tempfile.tempdir, str(uploads)
        self._gpu: tuple[float, s.GpuInfo | None] = (-GPU_CACHE_SECONDS, None)
        self.worker = WorkerProcess(data_dir) if run_worker else None
        if self.worker:
            self.worker.start()

    def close(self) -> None:
        if self.worker:
            self.worker.stop()
        tempfile.tempdir = self._old_tempdir
        self.db.close()
        self._lock.release()

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _get(session: Session, table, key: str, what: str):
        row = session.get(table, key)
        if row is None:
            raise NotFound(f"{what} not found")
        return row

    def _project(self, session: Session, project_id: str) -> ProjectRow:
        return self._get(session, ProjectRow, project_id, "Project")

    @staticmethod
    def _frames(session: Session, rows: list[FrameRow]) -> list[s.Frame]:
        """One extra query for the box counts of all rows together."""
        ids = [row.id for row in rows]
        boxes = {}
        for start in range(0, len(ids), 500):
            query = select(AnnotationRow.frame_id, func.count()).where(
                AnnotationRow.frame_id.in_(ids[start : start + 500])
            )
            boxes.update(session.execute(query.group_by(AnnotationRow.frame_id)).all())
        return [
            s.Frame(
                id=f.id,
                project_id=f.project_id,
                asset_id=f.asset_id,
                index=f.index,
                timestamp_s=f.timestamp_s,
                width=f.width,
                height=f.height,
                status=s.FrameStatus(f.status),
                is_seed=f.is_seed,
                box_count=boxes.get(f.id, 0),
                min_score=f.min_score,
                revision=f.revision,
            )  # fmt: skip
            for f in rows
        ]

    # ------------------------------------------------------------------ system

    def health(self) -> s.Health:
        checked, gpu = self._gpu
        if time.monotonic() - checked >= GPU_CACHE_SECONDS:
            gpu = _read_gpu()
            self._gpu = (time.monotonic(), gpu)
        return s.Health(mode="real", advisor=engine_registry.ADVISOR, gpu=gpu)

    # ------------------------------------------------------------------ projects & interview

    def _projects(self, session: Session, rows: list[ProjectRow]) -> list[s.Project]:
        ids = [row.id for row in rows]
        counts = {id_: s.ProjectCounts() for id_ in ids}
        for id_, status, is_seed, n in session.execute(
            select(FrameRow.project_id, FrameRow.status, FrameRow.is_seed, func.count())
            .where(FrameRow.project_id.in_(ids))
            .group_by(FrameRow.project_id, FrameRow.status, FrameRow.is_seed)
        ):
            c = counts[id_]
            c.frames += n
            c.seeds += n if is_seed else 0
            setattr(c, status, getattr(c, status) + n)
        for id_, n in session.execute(
            select(AssetRow.project_id, func.count()).where(AssetRow.project_id.in_(ids)).group_by(AssetRow.project_id)
        ):
            counts[id_].assets = n
        first = (
            select(FrameRow.project_id, func.min(FrameRow.index).label("index"))
            .where(FrameRow.project_id.in_(ids))
            .group_by(FrameRow.project_id)
            .subquery()
        )
        covers = dict(
            session.execute(
                select(FrameRow.project_id, FrameRow.id).join(
                    first, (FrameRow.project_id == first.c.project_id) & (FrameRow.index == first.c.index)
                )
            ).all()
        )
        return [
            s.Project(
                id=p.id,
                name=p.name,
                description=p.description,
                created_at=p.created_at,
                updated_at=p.updated_at,
                counts=counts[p.id],
                cover_frame_id=covers.get(p.id),
            )  # fmt: skip
            for p in rows
        ]

    def list_projects(self) -> list[s.Project]:
        with self.db.read() as session:
            return self._projects(
                session, session.scalars(select(ProjectRow).order_by(ProjectRow.created_at.desc())).all()
            )

    def create_project(self, body: s.ProjectCreate) -> s.Project:
        with self.db.write() as session:
            row = ProjectRow(name=body.name, description=body.description, spec=s.ProjectSpec().model_dump(mode="json"))
            session.add(row)
            session.flush()
            return self._projects(session, [row])[0]

    def get_project(self, project_id: str) -> s.Project:
        with self.db.read() as session:
            return self._projects(session, [self._project(session, project_id)])[0]

    def update_project(self, project_id: str, body: s.ProjectUpdate) -> s.Project:
        with self.db.write() as session:
            row = self._project(session, project_id)
            for key, value in body.model_dump(exclude_unset=True, exclude_none=True).items():
                setattr(row, key, value)
            session.flush()
            return self._projects(session, [row])[0]

    def delete_project(self, project_id: str) -> None:
        """Stop its jobs, then delete all rows at once so nothing can be fetched any more, then the files."""
        folder = self.storage.project(project_id)
        deadline = time.monotonic() + STOP_JOB_SECONDS
        while True:
            with self.db.write() as session:
                project = self._project(session, project_id)
                query = select(JobRow).where(JobRow.project_id == project_id, JobRow.status.in_(q.ACTIVE))
                for job in session.scalars(query).all():
                    q.cancel(session, job)
                if session.scalar(query.limit(1)) is None:
                    claim = discard(session, folder)
                    session.delete(project)
                    break
            if time.monotonic() > deadline:
                raise Conflict("A job of this project is still stopping. Try again in a moment.")
            time.sleep(0.2)
        empty_trash(self.db, self.storage, claim)  # the worker retries what is still open

    def get_spec(self, project_id: str) -> s.ProjectSpec:
        with self.db.read() as session:
            return s.ProjectSpec.model_validate(self._project(session, project_id).spec)

    def save_spec(self, project_id: str, body: s.ProjectSpec) -> s.ProjectSpec:
        with self.db.write() as session:
            self._project(session, project_id).spec = body.model_dump(mode="json")
        return body

    def start_suggest(self, project_id: str) -> s.Job:
        with self.db.write() as session:
            project = self._project(session, project_id)
            if session.scalar(select(FrameRow.id).where(FrameRow.project_id == project_id).limit(1)) is None:
                raise Conflict("There are no frames yet. Add files and extract frames first.")
            params = {"advisor": engine_registry.ADVISOR, "spec": project.spec}
            return q.to_schema(q.enqueue(session, project_id, s.JobKind.suggest, params))

    def get_suggestions(self, project_id: str) -> s.SuggestionResult:
        with self.db.read() as session:
            stored = self._project(session, project_id).suggestions
            if stored is None:
                raise NotFound("Class suggestions not found")
            result = s.SuggestionResult.model_validate(stored)
            examples = {id_ for c in result.classes for id_ in c.example_frame_ids}
            alive = set(session.scalars(select(FrameRow.id).where(FrameRow.id.in_(examples))))
            for c in result.classes:
                c.example_frame_ids = [id_ for id_ in c.example_frame_ids if id_ in alive]
            return result

    # ------------------------------------------------------------------ assets

    def _assets(self, session: Session, rows: list[AssetRow]) -> list[s.Asset]:
        ids = [row.id for row in rows]
        frames = dict(
            session.execute(
                select(FrameRow.asset_id, func.count()).where(FrameRow.asset_id.in_(ids)).group_by(FrameRow.asset_id)
            ).all()
        )
        return [
            s.Asset(
                id=a.id,
                project_id=a.project_id,
                filename=a.filename,
                kind=a.kind,
                size_bytes=a.size_bytes,
                width=a.width,
                height=a.height,
                duration_s=a.duration_s,
                frame_count=frames.get(a.id, 0),
                created_at=a.created_at,
            )  # fmt: skip
            for a in rows
        ]

    def list_assets(self, project_id: str) -> list[s.Asset]:
        with self.db.read() as session:
            self._project(session, project_id)
            query = select(AssetRow).where(AssetRow.project_id == project_id).order_by(AssetRow.created_at, AssetRow.id)
            return self._assets(session, session.scalars(query).all())

    @staticmethod
    def _media_kind(filename: str) -> tuple[Literal["image", "video"], str]:
        suffix = Path(filename).suffix.lower()
        if suffix not in VIDEO_SUFFIXES | IMAGE_SUFFIXES:
            raise Invalid(f"The format {suffix or filename} is not supported")
        return ("video" if suffix in VIDEO_SUFFIXES else "image"), suffix

    def _receive(self, project_id: str, relative: str, content: BinaryIO, kind: str, filename: str) -> media.MediaInfo:
        """Store an upload and check that it can be read. It stays reserved until a row refers to it."""
        with self.db.write() as session:
            self._project(session, project_id)
            reserve(session, relative, SERVER)
        path = self.storage.path(relative)
        try:
            with disk_errors():
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as out:
                    shutil.copyfileobj(content, out, 1024 * 1024)
            return media.probe_video(path) if kind == "video" else media.probe_image(path)
        except media.MediaError as exc:
            abandon(self.db, self.storage, relative)
            raise Invalid(f"{filename} is {exc}") from None
        except Exception:
            abandon(self.db, self.storage, relative)
            raise

    def add_asset(self, project_id: str, filename: str, content: BinaryIO) -> s.Asset:
        filename = display_name(filename)
        kind, suffix = self._media_kind(filename)
        asset_id = new_id()
        relative = self.storage.project(project_id, "assets", f"{asset_id}{suffix}")
        info = self._receive(project_id, relative, content, kind, filename)
        try:
            with self.db.write() as session:
                self._project(session, project_id)
                row = AssetRow(
                    id=asset_id, project_id=project_id, filename=filename, path=relative, kind=kind,
                    size_bytes=self.storage.path(relative).stat().st_size,
                    width=info.width, height=info.height, duration_s=info.duration_s,
                )  # fmt: skip
                session.add(row)
                publish(session, relative)
                session.flush()
                return self._assets(session, [row])[0]
        except Exception as exc:
            abandon(self.db, self.storage, relative)
            if isinstance(exc, (NotFound, OSError)):  # the project was deleted during the upload
                raise NotFound("Project not found") from None
            raise

    def delete_asset(self, asset_id: str) -> None:
        """An extraction that is busy with this file notices and drops it."""
        with self.db.write() as session:
            asset = self._get(session, AssetRow, asset_id, "Asset")
            claim = discard(session, asset.path, asset.frames_path)
            session.delete(asset)
        empty_trash(self.db, self.storage, claim)  # the worker retries what is still open

    def start_extract(self, project_id: str, body: s.ExtractRequest) -> s.Job:
        with self.db.write() as session:
            self._project(session, project_id)
            new = (AssetRow.project_id == project_id) & AssetRow.extracted_at.is_(None)
            if session.scalar(select(AssetRow.id).where(new, AssetRow.extract_job_id.is_(None)).limit(1)) is None:
                if session.scalar(select(AssetRow.id).where(new).limit(1)):
                    raise Conflict("These files are already being extracted")
                raise Conflict("There are no new files to extract")
            job = q.enqueue(session, project_id, s.JobKind.extract, body.model_dump(mode="json"))
            session.execute(
                update(AssetRow)
                .where(new, AssetRow.extract_job_id.is_(None))
                .values(extract_job_id=job.id, extract_error=None)
            )
            return q.to_schema(job)

    # ------------------------------------------------------------------ frames

    def list_frames(
        self, project_id: str, *, status: s.FrameStatus | None, is_seed: bool | None, class_id: str | None,
        sort: Literal["index", "score"], offset: int, limit: int,
    ) -> s.Page[s.Frame]:  # fmt: skip
        with self.db.read() as session:
            self._project(session, project_id)
            where = [FrameRow.project_id == project_id]
            if status is not None:
                where.append(FrameRow.status == status)
            if is_seed is not None:
                where.append(FrameRow.is_seed.is_(is_seed))
            if class_id is not None:
                has_class = (AnnotationRow.frame_id == FrameRow.id) & (AnnotationRow.class_id == class_id)
                where.append(select(AnnotationRow.id).where(has_class).exists())
            total = session.scalar(select(func.count()).select_from(FrameRow).where(*where)) or 0
            order = (
                [FrameRow.index]
                if sort == "index"
                else [FrameRow.min_score.is_(None), FrameRow.min_score, FrameRow.index]
            )
            rows = session.scalars(select(FrameRow).where(*where).order_by(*order).offset(offset).limit(limit)).all()
            return s.Page(items=self._frames(session, rows), total=total, offset=offset, limit=limit)

    def get_frame(self, frame_id: str) -> s.Frame:
        with self.db.read() as session:
            return self._frames(session, [self._get(session, FrameRow, frame_id, "Frame")])[0]

    def update_frame(self, frame_id: str, body: s.FrameUpdate) -> s.Frame:
        with self.db.write() as session:
            row = self._get(session, FrameRow, frame_id, "Frame")
            if body.is_seed is not None:
                row.is_seed = body.is_seed
            session.flush()
            return self._frames(session, [row])[0]

    def frame_image(self, frame_id: str, size: Literal["full", "thumb"]) -> Path:
        with self.db.read() as session:
            path = self.storage.path(self._get(session, FrameRow, frame_id, "Frame").path)
        wanted = media.thumb_path(path) if size == "thumb" else path
        if not path.is_file():
            raise NotFound("The image file is missing from the data folder")
        return wanted if wanted.is_file() else media.make_thumb(path)

    def select_seeds(self, project_id: str, body: s.SeedSelectRequest) -> list[s.Frame]:
        with self.db.write() as session:
            self._project(session, project_id)
            unlabeled = (FrameRow.project_id == project_id) & (FrameRow.status == s.FrameStatus.unlabeled)
            session.execute(update(FrameRow).where(unlabeled).values(is_seed=False))
            kept = session.scalars(
                select(FrameRow.phash).where(FrameRow.project_id == project_id, FrameRow.is_seed)
            ).all()
            free = session.execute(select(FrameRow.id, FrameRow.phash).where(unlabeled).order_by(FrameRow.index)).all()
            chosen = _most_varied(free, kept, body.count - len(kept))
            session.execute(update(FrameRow).where(FrameRow.id.in_(chosen)).values(is_seed=True))
            query = select(FrameRow).where(FrameRow.project_id == project_id, FrameRow.is_seed).order_by(FrameRow.index)
            return self._frames(session, session.scalars(query.execution_options(populate_existing=True)).all())

    # ------------------------------------------------------------------ classes

    def _classes(self, session: Session, rows: list[ClassRow]) -> list[s.LabelClass]:
        ids = [row.id for row in rows]
        query = select(AnnotationRow.class_id, func.count()).where(AnnotationRow.class_id.in_(ids))
        boxes = dict(session.execute(query.group_by(AnnotationRow.class_id)).all())
        return [
            s.LabelClass(
                id=c.id,
                project_id=c.project_id,
                name=c.name,
                description=c.description,
                prompts=c.prompts,
                color=c.color,
                box_count=boxes.get(c.id, 0),
            )  # fmt: skip
            for c in rows
        ]

    @staticmethod
    def _class_rows(session: Session, project_id: str) -> list[ClassRow]:
        query = select(ClassRow).where(ClassRow.project_id == project_id).order_by(ClassRow.position)
        return list(session.scalars(query))

    def list_classes(self, project_id: str) -> list[s.LabelClass]:
        with self.db.read() as session:
            self._project(session, project_id)
            return self._classes(session, self._class_rows(session, project_id))

    def create_class(self, project_id: str, body: s.ClassCreate) -> s.LabelClass:
        with self.db.write() as session:
            self._project(session, project_id)
            rows = self._class_rows(session, project_id)
            _check_class_name(rows, body.name)
            row = ClassRow(
                project_id=project_id, position=rows[-1].position + 1 if rows else 0, name=body.name,
                description=body.description, prompts=body.prompts or [body.name],
                color=body.color or COLORS[len(rows) % len(COLORS)],
            )  # fmt: skip
            session.add(row)
            session.flush()
            return self._classes(session, [row])[0]

    def update_class(self, class_id: str, body: s.ClassUpdate) -> s.LabelClass:
        with self.db.write() as session:
            row = self._get(session, ClassRow, class_id, "Class")
            if body.name:
                _check_class_name([c for c in self._class_rows(session, row.project_id) if c.id != class_id], body.name)
            for key, value in body.model_dump(exclude_unset=True, exclude_none=True).items():
                setattr(row, key, value)
            session.flush()
            return self._classes(session, [row])[0]

    def delete_class(self, class_id: str) -> None:
        """Every frame that loses a box gets a new revision and score, so an old screen cannot save over it."""
        with self.db.write() as session:
            row = self._get(session, ClassRow, class_id, "Class")
            affected = select(AnnotationRow.frame_id).where(AnnotationRow.class_id == class_id)
            lowest = (
                select(func.min(AnnotationRow.score))
                .where(AnnotationRow.frame_id == FrameRow.id, AnnotationRow.class_id != class_id)
                .scalar_subquery()
            )
            session.execute(
                update(FrameRow)
                .where(FrameRow.id.in_(affected))
                .values(revision=FrameRow.revision + 1, min_score=lowest)
                .execution_options(synchronize_session=False)
            )
            session.delete(row)

    # ------------------------------------------------------------------ annotations

    @staticmethod
    def _boxes(session: Session, frame_id: str) -> list[AnnotationRow]:
        query = select(AnnotationRow).where(AnnotationRow.frame_id == frame_id).order_by(AnnotationRow.position)
        return list(session.scalars(query))

    def _annotation_set(self, session: Session, frame: FrameRow) -> s.AnnotationSet:
        return s.AnnotationSet(
            frame_id=frame.id, revision=frame.revision, status=s.FrameStatus(frame.status),
            items=[annotation(row) for row in self._boxes(session, frame.id)],
        )  # fmt: skip

    def get_annotations(self, frame_id: str) -> s.AnnotationSet:
        with self.db.read() as session:
            return self._annotation_set(session, self._get(session, FrameRow, frame_id, "Frame"))

    def save_annotations(self, frame_id: str, body: s.AnnotationSave) -> s.AnnotationSet:
        with self.db.write() as session:
            frame = self._get(session, FrameRow, frame_id, "Frame")
            if body.revision != frame.revision:
                raise Conflict("This frame has changed. Reload it before saving.")
            classes = {row.id for row in self._class_rows(session, frame.project_id)}
            items = check_saved_items(body.items, frame.width, frame.height, classes)
            old = {row.id: row for row in self._boxes(session, frame_id)}
            sent = {item.id for item in items if item.id and item.id not in old}
            if sent and session.scalar(select(AnnotationRow.id).where(AnnotationRow.id.in_(sent)).limit(1)):
                raise Invalid("A box belongs to another frame")
            kept = set()
            for position, item in enumerate(items):
                # An id that no longer exists comes from "Keep my draft" after a conflict: the person wants that
                # box, so it is saved as a new one, under an id chosen here.
                row = old.get(item.id or "")
                if row is None:
                    row = AnnotationRow(frame_id=frame_id, source=merged_source(None).value)
                    session.add(row)
                elif row.class_id != item.class_id or [row.x, row.y, row.w, row.h] != item.bbox:
                    row.source, row.score = merged_source(row.source).value, None
                row.position, row.class_id = position, item.class_id
                row.x, row.y, row.w, row.h = item.bbox
                kept.add(row.id)
            for id_, row in old.items():
                if id_ not in kept:
                    session.delete(row)
            session.flush()
            by_engine = frame.status not in (s.FrameStatus.unlabeled, s.FrameStatus.labeled)
            frame.status = (s.FrameStatus.reviewed if by_engine else s.FrameStatus.labeled).value
            frame.human_edited = True
            frame.revision += 1
            frame.min_score = session.scalar(
                select(func.min(AnnotationRow.score)).where(AnnotationRow.frame_id == frame_id)
            )
            session.flush()
            return self._annotation_set(session, frame)

    def export_dataset(self, project_id: str, fmt: Literal["coco", "yolo"]) -> Path:
        """Every download gets an archive of its own, deleted an hour after it was finished. On Windows a download
        that is still going then keeps the file until it ends; elsewhere a deleted file stays readable."""
        with self.db.read() as session:
            self._project(session, project_id)
            selection = select_frames(session, project_id)
        if not selection.items:
            raise Conflict("There are no labeled or approved frames to export yet")
        relative = self.storage.project(project_id, "exports", f"{new_id()}.zip")
        with self.db.write() as session:
            self._project(session, project_id)
            reserve(session, relative, SERVER)
        path = self.storage.path(relative)
        try:
            with disk_errors():
                path.parent.mkdir(parents=True, exist_ok=True)
                write_export(self.storage.root, path, selection, fmt)
            with self.db.write() as session:
                self._project(session, project_id)
                expire(session, relative, KEEP_EXPORT)
        except FileNotFoundError:
            abandon(self.db, self.storage, relative)
            raise Conflict("The project changed during the export. Try again.") from None
        except Exception:
            abandon(self.db, self.storage, relative)
            raise
        return path

    # ------------------------------------------------------------------ auto-label & review

    def start_calibrate(self, project_id: str, body: s.CalibrateRequest) -> s.Job:
        with self.db.write() as session:
            self._project(session, project_id)
            own = [row.id for row in self._class_rows(session, project_id)]
            if body.class_ids is not None and set(body.class_ids) - set(own):
                raise Invalid("class_ids names a class that is not in this project")
            chosen = own if body.class_ids is None else body.class_ids
            basis = calibration_basis(session, project_id, chosen)
            if not chosen or not basis["seeds"]:
                raise Conflict("Calibration needs at least one class and one labeled seed frame")
            return q.to_schema(q.enqueue(session, project_id, s.JobKind.calibrate, {"class_ids": chosen}))

    def latest_calibration(self, project_id: str) -> s.Calibration:
        with self.db.read() as session:
            self._project(session, project_id)
            query = select(CalibrationRow).where(CalibrationRow.project_id == project_id)
            row = session.scalar(query.order_by(CalibrationRow.created_at.desc()).limit(1))
            if row is None:
                raise NotFound("No calibration has been run yet")
            return s.Calibration.model_validate(row.payload)

    def start_autolabel(self, project_id: str, body: s.AutoLabelRequest) -> s.Job:
        with self.db.write() as session:
            project = self._project(session, project_id)
            own = {row.id: row for row in self._class_rows(session, project_id)}
            if set(body.thresholds) - set(own):
                raise Invalid("thresholds names a class that is not in this project")
            if body.engine == s.AutoLabelEngine.zero_shot:
                prompts, limits, basis = self._calibrated(session, project_id, body.calibration_id, set(own))
            else:
                basis = None
                mine = FrameRow.project_id == project_id
                if session.scalar(select(FrameRow.id).where(mine, trainable()).limit(1)) is None:
                    raise Conflict("The active loop needs frames you have labeled or reviewed")
                prompts = {id_: (row.prompts or [row.name])[0] for id_, row in own.items()}
                limits = dict.fromkeys(prompts, ACTIVE_LOOP_THRESHOLD)
            if set(body.thresholds) - set(prompts):
                raise Conflict("A threshold was given for a class that was not calibrated. Run calibration again.")
            open_frame = (FrameRow.project_id == project_id) & open_to_engine(body.relabel_auto)
            if not prompts or session.scalar(select(FrameRow.id).where(open_frame).limit(1)) is None:
                raise Conflict("There are no frames left to label")
            params = {
                "engine": body.engine.value,
                "prompts": prompts,
                "limits": limits | body.thresholds,
                "relabel_auto": body.relabel_auto,
                "min_object_px": s.ProjectSpec.model_validate(project.spec).min_object_px,
                # The job checks again that the calibration still holds, because it may wait in the queue for hours.
                "calibration_id": body.calibration_id if basis else None,
                "basis": basis,
            }
            return q.to_schema(q.enqueue(session, project_id, s.JobKind.autolabel, params))

    @staticmethod
    def _calibrated(
        session: Session, project_id: str, calibration_id: str | None, own: set[str]
    ) -> tuple[dict[str, str], dict[str, float], dict]:
        if not calibration_id:
            raise Invalid("calibration_id is required for zero_shot")
        row = session.get(CalibrationRow, calibration_id)
        if row is None or row.project_id != project_id:
            raise NotFound("Calibration not found")
        chosen = [c for c in s.Calibration.model_validate(row.payload).classes if c.class_id in own]
        if not chosen:
            raise Conflict("None of the calibrated classes are in this project any more. Run calibration again.")
        if not still_calibrated(session, project_id, row.basis, [c.class_id for c in chosen]):
            raise Conflict("Seeds, prompts or answers changed after this calibration. Run calibration again.")
        return {c.class_id: c.prompt for c in chosen}, {c.class_id: c.threshold for c in chosen}, row.basis

    def review_frame(self, frame_id: str, body: s.ReviewRequest) -> s.Frame:
        with self.db.write() as session:
            row = self._get(session, FrameRow, frame_id, "Frame")
            row.status = after_review(row.status, body.action).value
            row.revision += 1  # an editor opened before this decision may no longer save over it
            session.flush()
            return self._frames(session, [row])[0]

    def bulk_accept(self, project_id: str, body: s.BulkAcceptRequest) -> s.BulkAcceptResult:
        """Frames without boxes have no score, so a person must look at them."""
        with self.db.write() as session:
            self._project(session, project_id)
            waiting = (FrameRow.project_id == project_id) & (FrameRow.status == s.FrameStatus.auto)
            accepted = session.execute(
                update(FrameRow)
                .where(waiting, FrameRow.min_score >= body.min_score)
                .values(status=s.FrameStatus.reviewed.value, revision=FrameRow.revision + 1)
                .execution_options(synchronize_session=False)
            ).rowcount
            remaining = session.scalar(select(func.count()).select_from(FrameRow).where(waiting)) or 0
            return s.BulkAcceptResult(accepted=accepted, remaining=remaining)

    # ------------------------------------------------------------------ training

    def training_options(self, project_id: str) -> s.TrainingOptions:
        with self.db.read() as session:
            spec = s.ProjectSpec.model_validate(self._project(session, project_id).spec)
            query = select(func.count()).select_from(FrameRow).where(FrameRow.project_id == project_id, trainable())
            frames = session.scalar(query) or 0
        model, reason = recommend_model(spec)
        warnings = [
            "Auto-label and training are simulated in this version. Scores and model files are placeholders, "
            "not results of your data."
        ]
        if frames < 100:
            warnings.append("Fewer than 100 frames are ready. Scores may not be stable yet.")
        return s.TrainingOptions(
            models=MODELS, recommended_model_id=model, reason=reason, defaults=s.TrainConfig(model_id=model),
            trainable_frames=frames, warnings=warnings,
        )  # fmt: skip

    def create_run(self, project_id: str, body: s.RunCreate) -> s.ModelRun:
        """The snapshot is made now, so whatever is edited or deleted later does not change this run."""
        config = body.config
        model = next((m for m in MODELS if m.id == config.model_id), None)
        if model is None:
            raise Invalid(f"Unknown model {config.model_id}")
        with self.db.read() as session:
            self._project(session, project_id)
            selection = select_frames(session, project_id, config.class_ids, config.include_auto_above)
        if len(selection.items) < 3:
            raise Conflict("Training needs at least 3 labeled or reviewed frames")
        splits = split_items(selection.items, config.split, config.seed)

        run_id = new_id()
        snapshot = self.storage.project(project_id, "snapshots", run_id)
        output = self.storage.project(project_id, "runs", run_id)
        with self.db.write() as session:
            self._project(session, project_id)
            reserve(session, snapshot, SERVER)
        try:
            with disk_errors():
                write_snapshot(self.storage.root, self.storage.path(snapshot), run_id, selection, splits, config)
            with self.db.write() as session:
                self._project(session, project_id)
                number = session.scalar(select(func.count()).select_from(RunRow).where(RunRow.project_id == project_id))
                job = q.enqueue(session, project_id, s.JobKind.train, {"run_id": run_id})
                row = RunRow(
                    id=run_id, project_id=project_id, job_id=job.id,
                    name=body.name or f"{model.label} #{(number or 0) + 1} ({SIMULATED.lower()})",
                    config=config.model_dump(mode="json"), split_counts={k: len(v) for k, v in splits.items()},
                    snapshot_path=snapshot, output_path=output,
                )  # fmt: skip
                session.add(row)
                publish(session, snapshot)
                session.flush()
                return _run(row, job)
        except FileNotFoundError:
            abandon(self.db, self.storage, snapshot)
            raise Conflict("The project changed while the dataset was copied. Try again.") from None
        except Exception:
            abandon(self.db, self.storage, snapshot)
            raise

    def list_runs(self, project_id: str) -> list[s.ModelRun]:
        with self.db.read() as session:
            self._project(session, project_id)
            query = select(RunRow, JobRow).join(JobRow, RunRow.job_id == JobRow.id)
            rows = session.execute(query.where(RunRow.project_id == project_id).order_by(RunRow.created_at.desc()))
            return [_run(run, job) for run, job in rows]

    def _run_row(self, session: Session, run_id: str) -> tuple[RunRow, JobRow]:
        run = self._get(session, RunRow, run_id, "Run")
        return run, session.get_one(JobRow, run.job_id)

    def _finished(self, session: Session, run_id: str) -> RunRow:
        run, job = self._run_row(session, run_id)
        if job.status != s.JobStatus.succeeded:
            raise Conflict("This training run has not finished successfully")
        return run

    def get_run(self, run_id: str) -> s.ModelRun:
        with self.db.read() as session:
            return _run(*self._run_row(session, run_id))

    def run_metrics(self, run_id: str) -> list[s.EpochMetric]:
        with self.db.read() as session:
            run, _ = self._run_row(session, run_id)
            query = select(JobEventRow.payload).where(JobEventRow.job_id == run.job_id).order_by(JobEventRow.seq)
            events = [s.JobEvent.model_validate(payload) for payload in session.scalars(query)]
            return [event.metric for event in events if event.metric]

    def run_report(self, run_id: str) -> s.RunReport:
        with self.db.read() as session:
            return s.RunReport.model_validate(self._finished(session, run_id).report)

    def run_previews(self, run_id: str) -> list[s.FramePrediction]:
        with self.db.read() as session:
            stored = self._finished(session, run_id).previews or {"items": []}
            return [s.FramePrediction.model_validate(item) for item in stored["items"]]

    def run_artifact(self, run_id: str, name: str) -> Path:
        with self.db.read() as session:
            run = self._finished(session, run_id)
            known = {a.name for a in s.RunReport.model_validate(run.report).artifacts}
            path = self.storage.path(run.output_path or "") / name
        if name not in known or not path.is_file():
            raise NotFound("File not found")
        return path

    def start_prediction(self, run_id: str, filename: str, content: BinaryIO) -> s.Prediction:
        filename = display_name(filename)
        kind, suffix = self._media_kind(filename)
        with self.db.read() as session:
            project_id = self._finished(session, run_id).project_id
        prediction_id = new_id()
        relative = self.storage.project(project_id, "predictions", f"{prediction_id}{suffix}")
        self._receive(project_id, relative, content, kind, filename)
        try:
            with self.db.write() as session:
                self._finished(session, run_id)
                job = q.enqueue(session, project_id, s.JobKind.predict, {"prediction_id": prediction_id})
                row = PredictionRow(
                    id=prediction_id, run_id=run_id, job_id=job.id, filename=filename, kind=kind, input_path=relative
                )
                session.add(row)
                publish(session, relative)
                session.flush()
                return _prediction(row, job)
        except Exception as exc:
            abandon(self.db, self.storage, relative)
            if isinstance(exc, (NotFound, IntegrityError)):
                raise NotFound("Run not found") from None
            raise

    def list_predictions(self, run_id: str) -> list[s.Prediction]:
        with self.db.read() as session:
            self._get(session, RunRow, run_id, "Run")
            query = select(PredictionRow, JobRow).join(JobRow, PredictionRow.job_id == JobRow.id)
            rows = session.execute(
                query.where(PredictionRow.run_id == run_id).order_by(PredictionRow.created_at.desc())
            )
            return [_prediction(row, job) for row, job in rows]

    def prediction_media(self, prediction_id: str) -> Path:
        with self.db.read() as session:
            row = self._get(session, PredictionRow, prediction_id, "Prediction")
            if row.output_path is None:
                raise Conflict("This prediction has not finished")
            path = self.storage.path(row.output_path)
        if not path.is_file():
            raise NotFound("The file is missing from the data folder")
        return path

    # ------------------------------------------------------------------ jobs

    def list_jobs(self, project_id: str) -> list[s.Job]:
        with self.db.read() as session:
            self._project(session, project_id)
            query = select(JobRow).where(JobRow.project_id == project_id).order_by(*q.NEWEST_FIRST)
            return [q.to_schema(row) for row in session.scalars(query)]

    def get_job(self, job_id: str) -> s.Job:
        with self.db.read() as session:
            return q.to_schema(self._get(session, JobRow, job_id, "Job"))

    def cancel_job(self, job_id: str) -> s.Job:
        """Usually done at once. When the job hangs with the write lock, this waits until the worker has killed it,
        which takes less time than SQLite waits for the lock."""
        with self.db.read() as session:
            if self._get(session, JobRow, job_id, "Job").status in q.FINISHED:
                raise Conflict("This job has already finished")
        marker = cancel_marker(self.storage.root, job_id)
        try:
            with suppress(OSError):  # such as a full disk; then only the row can tell
                marker.touch()
            with self.db.write() as session:
                job = self._get(session, JobRow, job_id, "Job")
                if job.status != s.JobStatus.canceled:  # the worker may have settled it already
                    q.cancel(session, job)
                return q.to_schema(job)
        finally:
            with suppress(OSError):
                marker.unlink(missing_ok=True)

    def job_events(self, job_id: str, after_seq: int) -> list[s.JobEvent]:
        if after_seq < 0:
            raise Invalid("after_seq cannot be negative")
        after_seq = min(after_seq, 2**62)  # SQLite integers are 64-bit
        with self.db.read() as session:
            return q.events(session, self._get(session, JobRow, job_id, "Job"), after_seq)


# --------------------------------------------------------------------------- pure helpers


def _run(row: RunRow, job: JobRow) -> s.ModelRun:
    report = row.report or {}
    return s.ModelRun(
        id=row.id, project_id=row.project_id, name=row.name, job_id=row.job_id, status=s.JobStatus(job.status),
        config=s.TrainConfig.model_validate(row.config), split_counts=row.split_counts,
        map50=report.get("map50"), map50_95=report.get("map50_95"),
        created_at=row.created_at, finished_at=job.finished_at,
    )  # fmt: skip


def _prediction(row: PredictionRow, job: JobRow) -> s.Prediction:
    done = job.status == s.JobStatus.succeeded
    return s.Prediction(
        id=row.id, run_id=row.run_id, job_id=row.job_id, filename=row.filename, kind=row.kind,
        status=s.JobStatus(job.status), media_url=f"/api/predictions/{row.id}/media" if done else None,
        created_at=row.created_at,
    )  # fmt: skip


def _check_class_name(others: list[ClassRow], name: str) -> None:
    if any(row.name.lower() == name.lower() for row in others):
        raise Conflict(f"The class {name} already exists")


def _most_varied(free, kept: list[str | None], count: int) -> list[str]:
    """Repeatedly take the frame that looks least like everything taken so far, by perceptual hash."""
    free = [(id_, int(code or "0", 16)) for id_, code in free]
    if count <= 0 or not free:
        return []
    known = [int(code or "0", 16) for code in kept]
    if not known:
        known = [free[len(free) // 2][1]]
        chosen = [free.pop(len(free) // 2)[0]]
    else:
        chosen = []
    nearest = [min((code ^ other).bit_count() for other in known) for _, code in free]
    while free and len(chosen) < count:
        best = max(range(len(free)), key=nearest.__getitem__)
        id_, code = free.pop(best)
        nearest.pop(best)
        chosen.append(id_)
        nearest = [min(d, (code ^ other).bit_count()) for d, (_, other) in zip(nearest, free, strict=True)]
    return chosen


def _read_gpu() -> s.GpuInfo | None:
    """Ask the NVIDIA driver. Importing PyTorch in the server just for this would cost seconds and VRAM."""
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    query = ["--query-gpu=name,memory.total,memory.used", "--format=csv,noheader,nounits"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run([exe, *query], capture_output=True, text=True, timeout=5, creationflags=flags)
        name, total, used = (part.strip() for part in done.stdout.splitlines()[0].rsplit(",", 2))
        return s.GpuInfo(name=name, vram_total_mb=int(total), vram_used_mb=int(used))
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return None
