"""In-memory Service with a demo project. Everything is lost on restart.

It follows the same rules the real service must follow (status changes, revision
checks, one GPU job at a time), so a UI built against it keeps working.
"""

from __future__ import annotations

import queue
import random
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, Literal

from PIL import Image

from . import schemas as s
from .calibration import Seed, calibrate
from .engines import ImageRef, JobCanceled, JobContext
from .mock_engines import HEIGHT, WIDTH, MockAutoLabeler, draw_scene, read_truth
from .service import Conflict, Invalid, NotFound

COLORS = ["#e4572e", "#2e86ab", "#f2b134", "#5fad56", "#9b5de5", "#00a6a6", "#d81159", "#8f6f4e"]
VIDEO_SUFFIXES = {".mp4", ".avi", ".mov", ".mkv", ".m4v", ".webm"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
HUMAN_DONE = {s.FrameStatus.labeled, s.FrameStatus.reviewed}
FINISHED = {s.JobStatus.succeeded, s.JobStatus.failed, s.JobStatus.canceled}

MODELS = [
    s.ModelOption(
        id="rfdetr-nano", family="rfdetr", label="RF-DETR Nano", size="nano", license="Apache-2.0", note="Fastest"
    ),
    s.ModelOption(id="rfdetr-small", family="rfdetr", label="RF-DETR Small", size="small", license="Apache-2.0"),
    s.ModelOption(id="rfdetr-medium", family="rfdetr", label="RF-DETR Medium", size="medium", license="Apache-2.0"),
    s.ModelOption(
        id="rfdetr-large",
        family="rfdetr",
        label="RF-DETR Large",
        size="large",
        license="Apache-2.0",
        note="Most accurate",
    ),
    s.ModelOption(
        id="yolo26n",
        family="yolo",
        label="YOLO26 Nano",
        size="nano",
        license="AGPL-3.0",
        note="Check the licence before use",
    ),
    s.ModelOption(
        id="yolo26s",
        family="yolo",
        label="YOLO26 Small",
        size="small",
        license="AGPL-3.0",
        note="Check the licence before use",
    ),
    s.ModelOption(
        id="yolo26m",
        family="yolo",
        label="YOLO26 Medium",
        size="medium",
        license="AGPL-3.0",
        note="Check the licence before use",
    ),
    s.ModelOption(
        id="fasterrcnn-r50",
        family="fasterrcnn",
        label="Faster R-CNN R50",
        size="medium",
        license="BSD-3-Clause",
        note="Classic CNN, for comparison",
    ),
]


def _now() -> datetime:
    return datetime.now(UTC)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class MockService:
    def __init__(self, speed: float = 1.0, demo: bool = True):
        """speed: multiplier for simulated work; 0 makes jobs instant, for tests."""
        self.speed = speed
        self.dir = Path(tempfile.mkdtemp(prefix="alt-mock-"))
        self.lock = threading.RLock()
        self.projects: dict[str, s.Project] = {}
        self.specs: dict[str, s.ProjectSpec] = {}
        self.suggestions: dict[str, s.SuggestionResult] = {}
        self.assets: dict[str, s.Asset] = {}
        self.asset_paths: dict[str, Path] = {}
        self.frames: dict[str, s.Frame] = {}
        self.frame_paths: dict[str, Path] = {}
        self.classes: dict[str, s.LabelClass] = {}
        self.boxes: dict[str, list[s.Annotation]] = {}
        self.human_edited: set[str] = set()  # frames whose boxes a person saved; engines never write to them
        self.calibrations: dict[str, s.Calibration] = {}
        self.runs: dict[str, s.ModelRun] = {}
        self.metrics: dict[str, list[s.EpochMetric]] = {}
        self.predictions: dict[str, s.Prediction] = {}
        self.jobs: dict[str, s.Job] = {}
        self.events: dict[str, list[s.JobEvent]] = {}
        self.cancels: dict[str, threading.Event] = {}
        self.queue: queue.Queue[tuple[str, Callable[[JobContext], str | None]]] = queue.Queue()
        threading.Thread(target=self._work, daemon=True).start()
        if demo:
            self._seed_demo()

    # ------------------------------------------------------------------ helpers

    def _get(self, table: dict[str, Any], key: str, what: str) -> Any:
        try:
            return table[key]
        except KeyError:
            raise NotFound(f"{what} not found") from None

    def _project_frames(self, project_id: str) -> list[s.Frame]:
        return sorted((f for f in self.frames.values() if f.project_id == project_id), key=lambda f: f.index)

    def _project_classes(self, project_id: str) -> list[s.LabelClass]:
        return [c for c in self.classes.values() if c.project_id == project_id]

    def _ref(self, frame: s.Frame) -> ImageRef:
        return ImageRef(frame.id, self.frame_paths[frame.id], frame.width, frame.height)

    def _set_boxes(self, frame: s.Frame, boxes: list[s.Annotation], status: s.FrameStatus) -> None:
        self.boxes[frame.id] = boxes
        frame.status = status
        frame.box_count = len(boxes)
        frame.min_score = min((b.score for b in boxes if b.score is not None), default=None)
        frame.revision += 1

    # ------------------------------------------------------------------ job queue

    def _enqueue(
        self, project_id: str, kind: s.JobKind, work: Callable[[JobContext], str | None], message: str
    ) -> s.Job:
        job = s.Job(
            id=_id("job"), project_id=project_id, kind=kind, status=s.JobStatus.queued,
            progress=0, message=message, created_at=_now(),
        )  # fmt: skip
        self.jobs[job.id] = job
        self.events[job.id] = []
        self.cancels[job.id] = threading.Event()
        self._emit(job, "progress")
        self.queue.put((job.id, work))
        return job

    def _emit(
        self, job: s.Job, kind: Literal["progress", "metric", "end"], metric: s.EpochMetric | None = None
    ) -> None:
        log = self.events[job.id]
        log.append(
            s.JobEvent(
                seq=len(log) + 1,
                type=kind,
                at=_now(),
                status=job.status,
                progress=job.progress,
                message=job.message,
                metric=metric,
            )  # fmt: skip
        )

    def _finish(self, job: s.Job, status: s.JobStatus, message: str) -> None:
        job.status, job.message, job.finished_at = status, message, _now()
        self._emit(job, "end")

    def _work(self) -> None:
        while True:
            job_id, work = self.queue.get()
            job = self.jobs[job_id]
            with self.lock:
                if job.status in FINISHED:
                    continue
                job.status, job.started_at = s.JobStatus.running, _now()
                self._emit(job, "progress")

            def on_progress(fraction: float, message: str, job: s.Job = job) -> None:
                with self.lock:
                    job.progress, job.message = fraction, message or job.message
                    self._emit(job, "progress")

            def on_metric(metric: s.EpochMetric, job: s.Job = job) -> None:
                with self.lock:
                    self._emit(job, "metric", metric)

            ctx = JobContext(on_progress, on_metric, self.cancels[job_id].is_set)
            try:
                result_id = work(ctx)
                with self.lock:
                    job.progress, job.result_id = 1, result_id
                    self._finish(job, s.JobStatus.succeeded, "Done")
            except JobCanceled:
                with self.lock:
                    self._finish(job, s.JobStatus.canceled, "Canceled")
            except Exception as exc:  # a job must never kill the queue
                with self.lock:
                    job.error = f"{type(exc).__name__}: {exc}"
                    self._finish(job, s.JobStatus.failed, "Failed")

    def _steps(self, ctx: JobContext, count: int, seconds: float, label: str) -> None:
        for i in range(count):
            ctx.check()
            time.sleep(seconds * self.speed)
            ctx.progress((i + 1) / count, f"{label} {i + 1}/{count}")

    def list_jobs(self, project_id: str) -> list[s.Job]:
        self.get_project(project_id)
        return [j for j in reversed(self.jobs.values()) if j.project_id == project_id]

    def get_job(self, job_id: str) -> s.Job:
        return self._get(self.jobs, job_id, "Job")

    def cancel_job(self, job_id: str) -> s.Job:
        with self.lock:
            job = self.get_job(job_id)
            if job.status in FINISHED:
                raise Conflict("This job has already finished")
            self.cancels[job_id].set()
            if job.status == s.JobStatus.queued:
                self._finish(job, s.JobStatus.canceled, "Canceled")
            return job

    def job_events(self, job_id: str, after_seq: int) -> list[s.JobEvent]:
        self.get_job(job_id)
        return self.events[job_id][after_seq:]

    # ------------------------------------------------------------------ system & projects

    def health(self) -> s.Health:
        return s.Health(
            mode="mock", advisor="mock", gpu=s.GpuInfo(name="Mock GPU", vram_total_mb=24564, vram_used_mb=1210)
        )

    def _with_counts(self, project: s.Project) -> s.Project:
        frames = self._project_frames(project.id)
        by_status = {status.value: sum(f.status == status for f in frames) for status in s.FrameStatus}
        counts = s.ProjectCounts(
            assets=sum(a.project_id == project.id for a in self.assets.values()),
            frames=len(frames),
            seeds=sum(f.is_seed for f in frames),
            **by_status,
        )
        return project.model_copy(update={"counts": counts, "cover_frame_id": frames[0].id if frames else None})

    def list_projects(self) -> list[s.Project]:
        with self.lock:
            return [self._with_counts(p) for p in reversed(self.projects.values())]

    def create_project(self, body: s.ProjectCreate) -> s.Project:
        project = s.Project(
            id=_id("prj"), name=body.name, description=body.description,
            created_at=_now(), updated_at=_now(), counts=s.ProjectCounts(),
        )  # fmt: skip
        with self.lock:
            self.projects[project.id] = project
            self.specs[project.id] = s.ProjectSpec()
        return project

    def get_project(self, project_id: str) -> s.Project:
        with self.lock:
            return self._with_counts(self._get(self.projects, project_id, "Project"))

    def update_project(self, project_id: str, body: s.ProjectUpdate) -> s.Project:
        with self.lock:
            project = self._get(self.projects, project_id, "Project")
            changes = body.model_dump(exclude_unset=True, exclude_none=True)
            self.projects[project_id] = project.model_copy(update={**changes, "updated_at": _now()})
            return self.get_project(project_id)

    def delete_project(self, project_id: str) -> None:
        with self.lock:
            self.get_project(project_id)
            for asset in [a for a in self.assets.values() if a.project_id == project_id]:
                self.delete_asset(asset.id)
            for job in self.jobs.values():
                if job.project_id == project_id:
                    self.cancels[job.id].set()
            for table in (self.classes, self.runs):
                for key in [k for k, v in table.items() if v.project_id == project_id]:
                    del table[key]
            del self.projects[project_id], self.specs[project_id]

    # ------------------------------------------------------------------ interview

    def get_spec(self, project_id: str) -> s.ProjectSpec:
        return self._get(self.specs, project_id, "Project")

    def save_spec(self, project_id: str, body: s.ProjectSpec) -> s.ProjectSpec:
        self.get_project(project_id)
        self.specs[project_id] = body
        return body

    def start_suggest(self, project_id: str) -> s.Job:
        with self.lock:
            self.get_project(project_id)
            frames = self._project_frames(project_id)
            if not frames:
                raise Conflict("There are no frames yet. Add files and extract frames first.")

            def work(ctx: JobContext) -> None:
                self._steps(ctx, 5, 0.5, "Reading frames")
                self.suggestions[project_id] = self._suggestion(frames[:20])

            return self._enqueue(project_id, s.JobKind.suggest, work, "Waiting in the queue")

    def _suggestion(self, frames: list[s.Frame]) -> s.SuggestionResult:
        seen: dict[str, list[str]] = {"person": [], "helmet": [], "forklift": []}
        for frame in frames:
            for kind in {kind for kind, _ in read_truth(self.frame_paths[frame.id])}:
                seen[kind].append(frame.id)
        text = {
            "person": ("A person standing or walking, with at least half the body visible.", ["person", "worker"]),
            "helmet": ("A safety helmet worn on the head.", ["safety helmet", "hard hat"]),
            "forklift": ("A whole forklift including its forks, moving or parked.", ["forklift", "forklift truck"]),
        }
        return s.SuggestionResult(
            engine="mock",
            sampled_frames=len(frames),
            classes=[
                s.ClassSuggestion(
                    name=kind,
                    description=text[kind][0],
                    prompts=text[kind][1],
                    seen_in_frames=len(ids),
                    example_frame_ids=ids[:3],
                    recommended=kind != "forklift",
                )  # fmt: skip
                for kind, ids in seen.items()
            ],
            follow_up_questions=[
                s.FollowUpQuestion(
                    id="helmet_not_worn",
                    question="Should a helmet that is held or lying around be labeled?",
                    why="Some frames show helmets that nobody is wearing.",
                    options=["Ya", "Tidak"],
                )  # fmt: skip
            ],
            labeling_guide=(
                "- Draw each box as tight to the object as you can.\n"
                "- Label **every** object of the chosen classes, including small ones in the background.\n"
                "- A helmet gets its own box, separate from the person."
            ),
            created_at=_now(),
        )

    def get_suggestions(self, project_id: str) -> s.SuggestionResult:
        self.get_project(project_id)
        return self._get(self.suggestions, project_id, "Class suggestions")

    # ------------------------------------------------------------------ assets & frames

    def list_assets(self, project_id: str) -> list[s.Asset]:
        self.get_project(project_id)
        return [a for a in self.assets.values() if a.project_id == project_id]

    def add_asset(self, project_id: str, filename: str, content: BinaryIO) -> s.Asset:
        self.get_project(project_id)
        suffix = Path(filename).suffix.lower()
        if suffix not in VIDEO_SUFFIXES | IMAGE_SUFFIXES:
            raise Invalid(f"The format {suffix or filename} is not supported")
        kind: Literal["image", "video"] = "video" if suffix in VIDEO_SUFFIXES else "image"
        asset_id = _id("ast")
        path = self.dir / f"{asset_id}{suffix}"
        with path.open("wb") as out:
            shutil.copyfileobj(content, out)
        width, height = WIDTH, HEIGHT
        if kind == "image":
            try:
                with Image.open(path) as image:
                    width, height = image.size
            except OSError:
                path.unlink()
                raise Invalid(f"{filename} is not a readable image") from None
        asset = s.Asset(
            id=asset_id, project_id=project_id, filename=filename, kind=kind, size_bytes=path.stat().st_size,
            width=width, height=height, duration_s=12.0 if kind == "video" else None, created_at=_now(),
        )  # fmt: skip
        with self.lock:
            self.assets[asset_id], self.asset_paths[asset_id] = asset, path
        return asset

    def delete_asset(self, asset_id: str) -> None:
        with self.lock:
            self._get(self.assets, asset_id, "Asset")
            for frame_id in [f.id for f in self.frames.values() if f.asset_id == asset_id]:
                del self.frames[frame_id]
                self.boxes.pop(frame_id, None)
            del self.assets[asset_id]

    def start_extract(self, project_id: str, body: s.ExtractRequest) -> s.Job:
        with self.lock:
            pending = [a for a in self.list_assets(project_id) if a.frame_count == 0]
            if not pending:
                raise Conflict("There are no new files to extract")

            def work(ctx: JobContext) -> None:
                self._steps(ctx, 4, 0.4, "Extracting")
                for asset in pending:
                    self._extract(
                        asset, min(int((asset.duration_s or 0) * body.fps), body.max_frames_per_asset), body.fps
                    )

            return self._enqueue(project_id, s.JobKind.extract, work, "Waiting in the queue")

    def _extract(self, asset: s.Asset, count: int, fps: float) -> None:
        """Videos become drawn scenes; uploaded images are used as they are."""
        with self.lock:
            index = max((f.index for f in self._project_frames(asset.project_id)), default=-1) + 1
            for i in range(count if asset.kind == "video" else 1):
                frame_id = _id("frm")
                path = self.dir / f"{frame_id}.jpg"
                if asset.kind == "video":
                    draw_scene(path, index + i, f"{asset.filename}  {i / fps:05.1f}s")
                else:
                    with Image.open(self.asset_paths[asset.id]) as image:
                        image.convert("RGB").save(path, quality=90)
                self.frame_paths[frame_id] = path
                self.boxes[frame_id] = []
                self.frames[frame_id] = s.Frame(
                    id=frame_id, project_id=asset.project_id, asset_id=asset.id, index=index + i,
                    timestamp_s=i / fps if asset.kind == "video" else None,
                    width=asset.width or WIDTH, height=asset.height or HEIGHT, status=s.FrameStatus.unlabeled,
                    is_seed=False, box_count=0, min_score=None, revision=0,
                )  # fmt: skip
                asset.frame_count += 1

    def list_frames(
        self, project_id: str, *, status: s.FrameStatus | None, is_seed: bool | None, class_id: str | None,
        sort: Literal["index", "score"], offset: int, limit: int,
    ) -> s.Page[s.Frame]:  # fmt: skip
        with self.lock:
            self.get_project(project_id)
            frames = [
                f
                for f in self._project_frames(project_id)
                if (status is None or f.status == status)
                and (is_seed is None or f.is_seed == is_seed)
                and (class_id is None or any(b.class_id == class_id for b in self.boxes[f.id]))
            ]
            if sort == "score":
                frames.sort(key=lambda f: 2.0 if f.min_score is None else f.min_score)
            return s.Page(items=frames[offset : offset + limit], total=len(frames), offset=offset, limit=limit)

    def get_frame(self, frame_id: str) -> s.Frame:
        return self._get(self.frames, frame_id, "Frame")

    def update_frame(self, frame_id: str, body: s.FrameUpdate) -> s.Frame:
        frame = self.get_frame(frame_id)
        if body.is_seed is not None:
            frame.is_seed = body.is_seed
        return frame

    def frame_image(self, frame_id: str, size: Literal["full", "thumb"]) -> Path:
        self.get_frame(frame_id)
        path = self.frame_paths[frame_id]
        if size == "full":
            return path
        thumb = path.with_suffix(".thumb.jpg")
        with self.lock:
            if not thumb.exists():
                with Image.open(path) as image:
                    image.thumbnail((320, 320))
                    image.save(thumb, quality=80)
        return thumb

    def select_seeds(self, project_id: str, body: s.SeedSelectRequest) -> list[s.Frame]:
        with self.lock:
            self.get_project(project_id)
            frames = self._project_frames(project_id)
            for frame in frames:
                if frame.status == s.FrameStatus.unlabeled:
                    frame.is_seed = False
            kept = sum(f.is_seed for f in frames)
            free = [f for f in frames if not f.is_seed and f.status == s.FrameStatus.unlabeled]
            want = min(max(body.count - kept, 0), len(free))
            for i in range(want):
                free[i * len(free) // want].is_seed = True
            return [f for f in frames if f.is_seed]

    # ------------------------------------------------------------------ classes & annotations

    def list_classes(self, project_id: str) -> list[s.LabelClass]:
        with self.lock:
            self.get_project(project_id)
            used = [b.class_id for f in self._project_frames(project_id) for b in self.boxes[f.id]]
            return [c.model_copy(update={"box_count": used.count(c.id)}) for c in self._project_classes(project_id)]

    def _check_class_name(self, project_id: str, name: str, ignore: str | None = None) -> None:
        if any(c.name.lower() == name.lower() and c.id != ignore for c in self._project_classes(project_id)):
            raise Conflict(f"The class {name} already exists")

    def create_class(self, project_id: str, body: s.ClassCreate) -> s.LabelClass:
        with self.lock:
            self.get_project(project_id)
            self._check_class_name(project_id, body.name)
            color = body.color or COLORS[len(self._project_classes(project_id)) % len(COLORS)]
            label = s.LabelClass(
                id=_id("cls"), project_id=project_id, name=body.name, description=body.description,
                prompts=body.prompts or [body.name], color=color,
            )  # fmt: skip
            self.classes[label.id] = label
            return label

    def update_class(self, class_id: str, body: s.ClassUpdate) -> s.LabelClass:
        with self.lock:
            label = self._get(self.classes, class_id, "Class")
            if body.name:
                self._check_class_name(label.project_id, body.name, ignore=class_id)
            self.classes[class_id] = label.model_copy(update=body.model_dump(exclude_unset=True, exclude_none=True))
            return self.classes[class_id]

    def delete_class(self, class_id: str) -> None:
        with self.lock:
            label = self._get(self.classes, class_id, "Class")
            for frame in self._project_frames(label.project_id):
                kept = [b for b in self.boxes[frame.id] if b.class_id != class_id]
                if len(kept) != len(self.boxes[frame.id]):
                    self._set_boxes(frame, kept, frame.status)
            del self.classes[class_id]

    def get_annotations(self, frame_id: str) -> s.AnnotationSet:
        frame = self.get_frame(frame_id)
        return s.AnnotationSet(
            frame_id=frame_id, revision=frame.revision, status=frame.status, items=self.boxes[frame_id]
        )

    def save_annotations(self, frame_id: str, body: s.AnnotationSave) -> s.AnnotationSet:
        with self.lock:
            frame = self.get_frame(frame_id)
            if body.revision != frame.revision:
                raise Conflict("This frame has changed. Reload it before saving.")
            known = {c.id for c in self._project_classes(frame.project_id)}
            before = {b.id: b for b in self.boxes[frame_id]}
            boxes = []
            for item in body.items:
                if item.class_id not in known:
                    raise Invalid("That class is not in this project")
                x, y, w, h = item.bbox
                if x < -0.5 or y < -0.5 or x + w > frame.width + 0.5 or y + h > frame.height + 0.5:
                    raise Invalid("A box is outside the image")
                boxes.append(self._merge(before.get(item.id or ""), item))
            self.human_edited.add(frame_id)
            by_engine = frame.status not in (s.FrameStatus.unlabeled, s.FrameStatus.labeled)
            self._set_boxes(frame, boxes, s.FrameStatus.reviewed if by_engine else s.FrameStatus.labeled)
            return self.get_annotations(frame_id)

    @staticmethod
    def _merge(old: s.Annotation | None, new: s.AnnotationIn) -> s.Annotation:
        if old is None:
            return s.Annotation(
                id=_id("box"), class_id=new.class_id, bbox=new.bbox, source=s.AnnotationSource.manual, score=None
            )
        if old.class_id == new.class_id and old.bbox == new.bbox:
            return old
        source = s.AnnotationSource.manual if old.source == s.AnnotationSource.manual else s.AnnotationSource.corrected
        return s.Annotation(id=old.id, class_id=new.class_id, bbox=new.bbox, source=source, score=None)

    def export_dataset(self, project_id: str, fmt: Literal["coco", "yolo"]) -> Path:
        self.get_project(project_id)
        path = self.dir / f"{project_id}-{fmt}.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("README.txt", f"Sample {fmt} export from the mock server. It is not a real dataset yet.\n")
        return path

    # ------------------------------------------------------------------ auto-label & review

    def start_calibrate(self, project_id: str, body: s.CalibrateRequest) -> s.Job:
        with self.lock:
            self.get_project(project_id)
            classes = [c for c in self._project_classes(project_id) if body.class_ids is None or c.id in body.class_ids]
            seeds = [f for f in self._project_frames(project_id) if f.is_seed and f.status in HUMAN_DONE]
            if not classes or not seeds:
                raise Conflict("Calibration needs at least one class and one labeled seed frame")
            samples = [Seed(self._ref(f), [(b.class_id, tuple(b.bbox)) for b in self.boxes[f.id]]) for f in seeds]

            def work(ctx: JobContext) -> str:
                labeler = MockAutoLabeler(0.05 * self.speed)
                results = calibrate(labeler, samples, {c.id: c.prompts or [c.name] for c in classes}, ctx)
                weak = any(r.verdict in ("poor", "no_examples") for r in results)
                calibration = s.Calibration(
                    id=_id("cal"), project_id=project_id, engine=labeler.name, seed_frames=len(samples),
                    classes=results, recommendation="active_loop" if weak else "zero_shot", created_at=_now(),
                )  # fmt: skip
                self.calibrations[calibration.id] = calibration
                return calibration.id

            return self._enqueue(project_id, s.JobKind.calibrate, work, "Waiting in the queue")

    def latest_calibration(self, project_id: str) -> s.Calibration:
        self.get_project(project_id)
        mine = [c for c in self.calibrations.values() if c.project_id == project_id]
        if not mine:
            raise NotFound("No calibration has been run yet")
        return mine[-1]

    def start_autolabel(self, project_id: str, body: s.AutoLabelRequest) -> s.Job:
        with self.lock:
            self.get_project(project_id)
            own = {c.id: c for c in self._project_classes(project_id)}
            if set(body.thresholds) - set(own):
                raise Invalid("thresholds names a class that is not in this project")
            if body.engine == s.AutoLabelEngine.zero_shot:
                if not body.calibration_id:
                    raise Invalid("calibration_id is required for zero_shot")
                calibration = self._get(self.calibrations, body.calibration_id, "Calibration")
                if calibration.project_id != project_id:
                    raise NotFound("Calibration not found")
                chosen = [c for c in calibration.classes if c.class_id in own]
                if not chosen:
                    raise Conflict(
                        "None of the calibrated classes are in this project any more. Run calibration again."
                    )
                prompts = {c.class_id: c.prompt for c in chosen}
                limits = {c.class_id: c.threshold for c in chosen} | body.thresholds
            else:
                if not any(f.status in HUMAN_DONE for f in self._project_frames(project_id)):
                    raise Conflict("The active loop needs frames you have labeled or reviewed")
                prompts = {c.id: (c.prompts or [c.name])[0] for c in own.values()}
                limits = {class_id: 0.4 for class_id in prompts} | body.thresholds
            wanted = {s.FrameStatus.unlabeled} | ({s.FrameStatus.auto} if body.relabel_auto else set())

            def open_to_engine(frame: s.Frame) -> bool:
                """A reopened frame is `auto` again, but boxes a person saved on it still belong to that person.
                Seed frames wait for a person too: labeling them by machine would make the seed count lie."""
                pending_seed = frame.is_seed and frame.status == s.FrameStatus.unlabeled
                return frame.status in wanted and frame.id not in self.human_edited and not pending_seed

            frames = [f for f in self._project_frames(project_id) if open_to_engine(f)]
            if not frames:
                raise Conflict("There are no frames left to label")

            def work(ctx: JobContext) -> None:
                labeler = MockAutoLabeler(0.15 * self.speed)
                results = labeler.detect([self._ref(f) for f in frames], prompts, min(limits.values(), default=0), ctx)
                for i, (frame, result) in enumerate(zip(frames, results, strict=True), start=1):
                    with self.lock:
                        boxes = [
                            s.Annotation(
                                id=_id("box"),
                                class_id=d.class_id,
                                bbox=_clip(d.box, frame),
                                source=s.AnnotationSource.auto,
                                score=d.score,
                            )  # fmt: skip
                            for d in result.detections
                            if d.score >= limits[d.class_id] and d.class_id in self.classes  # deleted meanwhile
                        ]
                        if frame.id in self.frames and open_to_engine(frame):  # a person may have got there first
                            self._set_boxes(frame, boxes, s.FrameStatus.auto)
                    ctx.progress(i / len(frames), f"Frame {i} of {len(frames)}")

            return self._enqueue(project_id, s.JobKind.autolabel, work, "Waiting in the queue")

    def review_frame(self, frame_id: str, body: s.ReviewRequest) -> s.Frame:
        with self.lock:
            frame = self.get_frame(frame_id)
            if frame.status in (s.FrameStatus.unlabeled, s.FrameStatus.labeled):
                raise Conflict("Only auto-labeled frames can be reviewed")
            target = {"accept": s.FrameStatus.reviewed, "reject": s.FrameStatus.rejected, "reopen": s.FrameStatus.auto}
            frame.status = target[body.action]
            return frame

    def bulk_accept(self, project_id: str, body: s.BulkAcceptRequest) -> s.BulkAcceptResult:
        """Frames without boxes have no score, so a person must look at them."""
        with self.lock:
            self.get_project(project_id)
            waiting = [f for f in self._project_frames(project_id) if f.status == s.FrameStatus.auto]
            accepted = [f for f in waiting if f.min_score is not None and f.min_score >= body.min_score]
            for frame in accepted:
                frame.status = s.FrameStatus.reviewed
            return s.BulkAcceptResult(accepted=len(accepted), remaining=len(waiting) - len(accepted))

    # ------------------------------------------------------------------ training

    def _trainable(self, project_id: str, include_auto_above: float | None = None) -> int:
        return sum(
            f.status in HUMAN_DONE
            or (
                include_auto_above is not None
                and f.status == s.FrameStatus.auto
                and f.min_score is not None
                and f.min_score >= include_auto_above
            )
            for f in self._project_frames(project_id)
        )

    def training_options(self, project_id: str) -> s.TrainingOptions:
        self.get_project(project_id)
        spec = self.specs[project_id]
        if spec.deploy_target in (s.DeployTarget.edge, s.DeployTarget.cpu):
            model, reason = "rfdetr-nano", "The model will run on an edge device or a CPU, so the smallest one fits."
        elif spec.priority == s.Priority.speed:
            model, reason = "rfdetr-nano", "Your answers put speed first."
        elif spec.priority == s.Priority.accuracy:
            model, reason = "rfdetr-medium", "Your answers put accuracy first."
        else:
            model, reason = "rfdetr-small", "A balance of speed and accuracy."
        frames = self._trainable(project_id)
        return s.TrainingOptions(
            models=MODELS, recommended_model_id=model, reason=reason, defaults=s.TrainConfig(model_id=model),
            trainable_frames=frames,
            warnings=["Fewer than 100 frames are ready. Scores may not be stable yet."] if frames < 100 else [],
        )  # fmt: skip

    def create_run(self, project_id: str, body: s.RunCreate) -> s.ModelRun:
        with self.lock:
            self.get_project(project_id)
            model = next((m for m in MODELS if m.id == body.config.model_id), None)
            if model is None:
                raise Invalid(f"Unknown model {body.config.model_id}")
            total = self._trainable(project_id, body.config.include_auto_above)
            if total < 3:
                raise Conflict("Training needs at least 3 labeled or reviewed frames")
            split = body.config.split
            val, test = max(1, round(total * split.val)), round(total * split.test)
            number = sum(r.project_id == project_id for r in self.runs.values()) + 1
            run = s.ModelRun(
                id=_id("run"), project_id=project_id, name=body.name or f"{model.label} #{number}", job_id="",
                status=s.JobStatus.queued, config=body.config,
                split_counts={"train": total - val - test, "val": val, "test": test}, created_at=_now(),
            )  # fmt: skip
            self.runs[run.id], self.metrics[run.id] = run, []
            run.job_id = self._enqueue(
                project_id, s.JobKind.train, lambda ctx: self._train(run, ctx), "Waiting for the GPU"
            ).id
            return self.get_run(run.id)

    def _train(self, run: s.ModelRun, ctx: JobContext) -> str:
        epochs, rng = run.config.epochs, random.Random(run.id)
        for epoch in range(1, epochs + 1):
            ctx.check()
            time.sleep(0.4 * self.speed)
            done = 1 - 0.94 ** (epoch * 60 / epochs)
            metric = s.EpochMetric(
                epoch=epoch, epochs=epochs,
                train_loss=round(2.4 - 1.9 * done + rng.uniform(-0.04, 0.04), 4),
                val_loss=round(2.6 - 1.7 * done + rng.uniform(-0.07, 0.07), 4),
                map50=round(max(0.0, 0.88 * done + rng.uniform(-0.02, 0.02)), 4),
                map50_95=round(max(0.0, 0.61 * done + rng.uniform(-0.02, 0.02)), 4),
                lr=round(1e-4 * (1 - 0.9 * epoch / epochs), 8),
            )  # fmt: skip
            self.metrics[run.id].append(metric)
            ctx.metric(metric)
            ctx.progress(epoch / epochs, f"Epoch {epoch} of {epochs}")
        best = max(self.metrics[run.id], key=lambda m: m.map50_95 or 0)
        run.map50, run.map50_95 = best.map50, best.map50_95
        return run.id

    def get_run(self, run_id: str) -> s.ModelRun:
        run = self._get(self.runs, run_id, "Run")
        job = self.jobs[run.job_id]
        return run.model_copy(update={"status": job.status, "finished_at": job.finished_at})

    def list_runs(self, project_id: str) -> list[s.ModelRun]:
        self.get_project(project_id)
        return [self.get_run(r.id) for r in reversed(self.runs.values()) if r.project_id == project_id]

    def run_metrics(self, run_id: str) -> list[s.EpochMetric]:
        self.get_run(run_id)
        return self.metrics[run_id]

    def _finished_run(self, run_id: str) -> s.ModelRun:
        run = self.get_run(run_id)
        if run.status != s.JobStatus.succeeded:
            raise Conflict("This training run has not finished successfully")
        return run

    def run_report(self, run_id: str) -> s.RunReport:
        run = self._finished_run(run_id)
        rng = random.Random(run_id)
        classes = self._project_classes(run.project_id)
        per_class = []
        for label in classes:
            ap = round(rng.uniform(0.7, 0.95), 3)
            per_class.append(
                s.ClassMetric(
                    class_id=label.id,
                    name=label.name,
                    precision=round(ap - 0.02, 3),
                    recall=round(ap - 0.06, 3),
                    ap50=ap,
                    ap50_95=round(ap * 0.68, 3),
                    support=rng.randint(12, 90),
                    pr_curve=[(r / 20, round(max(0.0, 1 - (r / 20) ** (ap * 9)), 3)) for r in range(21)],
                )  # fmt: skip
            )
        size = len(classes) + 1
        matrix = [[rng.randint(30, 80) if i == j else rng.randint(0, 6) for j in range(size)] for i in range(size)]
        matrix[-1][-1] = 0  # background predicted as background is not counted
        count = max(len(per_class), 1)
        best = max(self.metrics[run_id], key=lambda m: m.map50_95 or 0)
        return s.RunReport(
            run_id=run_id, evaluated_on="test" if run.split_counts["test"] else "val", best_epoch=best.epoch,
            map50=run.map50 or 0, map50_95=run.map50_95 or 0,
            precision=round(sum(c.precision for c in per_class) / count, 3),
            recall=round(sum(c.recall for c in per_class) / count, 3),
            per_class=per_class,
            confusion=s.ConfusionMatrix(labels=[c.name for c in classes] + ["background"], matrix=matrix),
            artifacts=[
                s.Artifact(name=name, kind=kind, size_bytes=size_bytes, url=f"/api/runs/{run_id}/artifacts/{name}")
                for name, kind, size_bytes in (
                    ("best.pt", "weights", 121_000_000), ("best.onnx", "onnx", 116_000_000), ("train.log", "log", 9_000)
                )  # fmt: skip
            ],
            preview_frame_ids=[p.frame_id for p in self.run_previews(run_id)],
        )  # fmt: skip

    def run_previews(self, run_id: str) -> list[s.FramePrediction]:
        run = self._finished_run(run_id)
        with self.lock:
            frames = [f for f in self._project_frames(run.project_id) if f.status in HUMAN_DONE][:8]
            prompts = {c.id: c.name for c in self._project_classes(run.project_id)}
            results = MockAutoLabeler().detect([self._ref(f) for f in frames], prompts, 0.4, JobContext())
            return [
                s.FramePrediction(
                    frame_id=frame.id,
                    truth=self.boxes[frame.id],
                    predicted=[
                        s.PredictedBox(class_id=d.class_id, bbox=_clip(d.box, frame), score=d.score)
                        for d in result.detections
                    ],
                )  # fmt: skip
                for frame, result in zip(frames, results, strict=True)
            ]

    def run_artifact(self, run_id: str, name: str) -> Path:
        if name not in {a.name for a in self.run_report(run_id).artifacts}:
            raise NotFound("File not found")
        path = self.dir / f"{run_id}-{name}"
        path.write_text("Sample file from the mock server. It is not a trained model.\n", encoding="utf-8")
        return path

    def start_prediction(self, run_id: str, filename: str, content: BinaryIO) -> s.Prediction:
        run = self._finished_run(run_id)
        suffix = Path(filename).suffix.lower()
        if suffix not in VIDEO_SUFFIXES | IMAGE_SUFFIXES:
            raise Invalid(f"The format {suffix or filename} is not supported")
        prediction_id = _id("prd")
        with (self.dir / f"{prediction_id}{suffix}").open("wb") as out:
            shutil.copyfileobj(content, out)

        def work(ctx: JobContext) -> str:
            self._steps(ctx, 5, 0.4, "Predicting")
            return prediction_id

        with self.lock:
            job = self._enqueue(run.project_id, s.JobKind.predict, work, "Waiting for the GPU")
            self.predictions[prediction_id] = s.Prediction(
                id=prediction_id, run_id=run_id, job_id=job.id, filename=filename,
                kind="video" if suffix in VIDEO_SUFFIXES else "image", status=job.status,
                media_url=None, created_at=_now(),
            )  # fmt: skip
            return self._prediction(prediction_id)

    def _prediction(self, prediction_id: str) -> s.Prediction:
        prediction = self._get(self.predictions, prediction_id, "Prediction")
        status = self.jobs[prediction.job_id].status
        url = f"/api/predictions/{prediction_id}/media" if status == s.JobStatus.succeeded else None
        return prediction.model_copy(update={"status": status, "media_url": url})

    def list_predictions(self, run_id: str) -> list[s.Prediction]:
        self.get_run(run_id)
        return [self._prediction(p.id) for p in reversed(self.predictions.values()) if p.run_id == run_id]

    def prediction_media(self, prediction_id: str) -> Path:
        """The mock returns the upload unchanged, without boxes drawn on it."""
        prediction = self._prediction(prediction_id)
        if prediction.status != s.JobStatus.succeeded:
            raise Conflict("This prediction has not finished")
        return self.dir / f"{prediction_id}{Path(prediction.filename).suffix.lower()}"

    # ------------------------------------------------------------------ demo data

    def _seed_demo(self) -> None:
        """One empty project, and one that has been through every step."""
        self.create_project(s.ProjectCreate(name="Empty project", description="Start here"))
        project = self.create_project(
            s.ProjectCreate(name="Warehouse demo", description="People, helmets and forklifts")
        )
        self.save_spec(
            project.id,
            s.ProjectSpec(
                goal=s.Goal.ppe,
                goal_note="Detect workers without a helmet in the warehouse",
                lighting=["day", "night"],
                objects=[s.ObjectSpec(name="person"), s.ObjectSpec(name="helmet")],
                camera_angle="high_angle",
            ),  # fmt: skip
        )
        for name, seconds in (("warehouse-cam1.mp4", 28.0), ("warehouse-cam2.mp4", 20.0)):
            asset = s.Asset(
                id=_id("ast"), project_id=project.id, filename=name, kind="video", size_bytes=int(seconds * 1_400_000),
                width=WIDTH, height=HEIGHT, duration_s=seconds, created_at=_now(),
            )  # fmt: skip
            self.assets[asset.id] = asset
            self._extract(asset, int(seconds), 1.0)
        frames = self._project_frames(project.id)
        self.suggestions[project.id] = suggestion = self._suggestion(frames[:20])
        ids = {
            c.name: self.create_class(
                project.id, s.ClassCreate(name=c.name, description=c.description, prompts=c.prompts)
            ).id
            for c in suggestion.classes
        }
        for frame in self.select_seeds(project.id, s.SeedSelectRequest(count=12)):
            truth = read_truth(self.frame_paths[frame.id])
            items = [s.AnnotationIn(class_id=ids[kind], bbox=_clip(box, frame)) for kind, box in truth]
            self.save_annotations(frame.id, s.AnnotationSave(revision=frame.revision, items=items))

        speed, self.speed = self.speed, 0
        calibration = self._wait(self.start_calibrate(project.id, s.CalibrateRequest()))
        self._wait(self.start_autolabel(project.id, s.AutoLabelRequest(calibration_id=calibration.result_id)))
        # Scores are random, so accept the surest quarter rather than a fixed score: both queues always have frames.
        scores = sorted(f.min_score for f in self._project_frames(project.id) if f.min_score is not None)
        self.bulk_accept(project.id, s.BulkAcceptRequest(min_score=scores[len(scores) * 3 // 4]))
        run = self.create_run(project.id, s.RunCreate(config=s.TrainConfig(model_id="rfdetr-small", epochs=60)))
        self._wait(self.get_job(run.job_id))
        self.speed = speed

    def _wait(self, job: s.Job) -> s.Job:
        while job.status not in FINISHED:
            time.sleep(0.005)
        if job.status != s.JobStatus.succeeded:
            raise RuntimeError(job.error)
        return job


def _clip(box: tuple[float, float, float, float], frame: s.Frame) -> list[float]:
    x, y, w, h = box
    x0, y0 = max(x, 0.0), max(y, 0.0)
    return [
        round(x0, 1),
        round(y0, 1),
        round(max(min(x + w, frame.width) - x0, 1.0), 1),
        round(max(min(y + h, frame.height) - y0, 1.0), 1),
    ]
