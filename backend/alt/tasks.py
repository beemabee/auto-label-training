"""What each kind of job does. Runs in the job's own process; see job_runner.py.

A task returns an `Outcome`. Its `save` runs in the transaction that also ends the job, so a result and the
`succeeded` status always appear together. Results that arrive bit by bit (frames of one file, boxes of one
frame) are written in transactions that first check the job still owns itself.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from . import engine_registry, media
from . import schemas as s
from .calibration import Seed, calibrate
from .catalog import MODELS
from .db import (
    AnnotationRow,
    AssetRow,
    CalibrationRow,
    ClassRow,
    Database,
    FrameRow,
    JobRow,
    PredictionRow,
    ProjectRow,
    RunRow,
    disk_errors,
    new_id,
    now,
)
from .engine_registry import SIMULATED
from .engines import ImageRef, JobContext
from .jobs import JobFailed, owned, publishing
from .rules import HUMAN_DONE, clean_detections
from .storage import JOB, Storage, abandon, publish, reserve

SAMPLE_FRAMES = 20
PREVIEW_FRAMES = 8
PREVIEW_MIN_SCORE = 0.4


@dataclass
class Task:
    db: Database
    storage: Storage
    job: JobRow  # as it was when claimed; its state may have moved on
    ctx: JobContext


@dataclass
class Outcome:
    message: str
    result_id: str | None = None
    save: Callable[[Session], None] = lambda session: None


def _ref(storage: Storage, frame: FrameRow) -> ImageRef:
    return ImageRef(frame.id, storage.path(frame.path), frame.width, frame.height)


def _count(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# --------------------------------------------------------------------------- extract


class _AssetGone(Exception):
    pass


def extract(task: Task) -> Outcome:
    """One file at a time. The frames of a file become visible all at once, or not at all."""
    settings = s.ExtractRequest.model_validate(task.job.params)
    with task.db.read() as session:
        query = select(AssetRow.id).where(AssetRow.extract_job_id == task.job.id, AssetRow.extracted_at.is_(None))
        asset_ids = session.scalars(query.order_by(AssetRow.created_at)).all()
    frames = duplicates = done = 0
    notes: list[str] = []
    for number, asset_id in enumerate(asset_ids):
        try:
            name, result = _extract_asset(task, asset_id, settings, number / len(asset_ids), 1 / len(asset_ids))
        except _AssetGone:
            continue  # deleted meanwhile, with everything that belonged to it
        except media.MediaError as exc:
            with task.db.write() as session:
                owned(session, task.job.id, task.job.attempt)
                asset = session.get(AssetRow, asset_id)
                if asset is not None:
                    asset.extract_error = str(exc)
                    notes.append(f"{asset.filename}: {exc}.")
            continue
        done += 1
        frames += len(result.frames)
        duplicates += result.duplicates
        if result.warning:
            notes.append(f"{name}: {result.warning}.")
    if asset_ids and not done:
        raise JobFailed(" ".join(notes) or "The files were deleted before they were extracted.")
    dropped = f", {_count(duplicates, 'near-duplicate')} dropped" if settings.dedupe else ""
    summary = f"{_count(frames, 'frame')} from {_count(done, 'file')}{dropped}."
    return Outcome(" ".join([summary, *notes]))


def _extract_asset(
    task: Task, asset_id: str, settings: s.ExtractRequest, start: float, share: float
) -> tuple[str, media.Extraction]:
    with task.db.write() as session:
        owned(session, task.job.id, task.job.attempt)
        asset = session.get(AssetRow, asset_id)
        if asset is None:
            raise _AssetGone
        # A new folder per attempt, reserved until the frames are published. Whatever goes wrong, leftovers are
        # cleaned up and never mixed with the frames of another attempt.
        folder = task.storage.project(asset.project_id, "frames", f"{asset_id}-{new_id()[:8]}")
        reserve(session, folder, JOB)
        filename, kind, source = asset.filename, asset.kind, task.storage.path(asset.path)

    checked = time.monotonic()

    def tick(fraction: float, kept: int) -> None:
        nonlocal checked
        task.ctx.check()
        if time.monotonic() - checked > 1:
            checked = time.monotonic()
            with task.db.read() as session:
                if session.get(AssetRow, asset_id) is None:
                    raise _AssetGone
        task.ctx.progress(start + share * fraction, f"{filename}: {_count(kept, 'frame')}")

    out_dir = task.storage.path(folder)
    try:
        with disk_errors():
            if kind == "video":
                result = media.extract_video(
                    source,
                    out_dir,
                    fps=settings.fps,
                    dedupe_threshold=settings.dedupe_threshold if settings.dedupe else None,
                    max_frames=settings.max_frames_per_asset,
                    tick=tick,
                )
            else:
                tick(0, 0)
                result = media.extract_image(source, out_dir)
        with task.db.write() as session:
            publishing(session, task.job.id, task.job.attempt)
            _publish(session, asset_id, folder, result)
    except Exception:
        abandon(task.db, task.storage, folder)
        raise
    return filename, result


def _publish(session: Session, asset_id: str, folder: str, result: media.Extraction) -> None:
    asset = session.get(AssetRow, asset_id)
    if asset is None:
        raise _AssetGone
    last = session.scalar(select(func.max(FrameRow.index)).where(FrameRow.project_id == asset.project_id))
    first = 0 if last is None else last + 1
    session.execute(
        insert(FrameRow),
        [
            {
                "id": new_id(),
                "project_id": asset.project_id,
                "asset_id": asset_id,
                "index": first + i,
                "timestamp_s": frame.timestamp_s,
                "path": f"{folder}/{frame.name}",
                "width": frame.width,
                "height": frame.height,
                "phash": frame.phash,
            }
            for i, frame in enumerate(result.frames)
        ],
    )
    asset.extracted_at, asset.extract_job_id, asset.extract_error = now(), None, None
    asset.frames_path = folder
    publish(session, folder)


# --------------------------------------------------------------------------- suggest


def suggest(task: Task) -> Outcome:
    project_id = task.job.project_id
    with task.db.read() as session:
        frames = session.scalars(
            select(FrameRow).where(FrameRow.project_id == project_id).order_by(FrameRow.index)
        ).all()
    if not frames:
        raise JobFailed("There are no frames left to look at.")
    count = min(SAMPLE_FRAMES, len(frames))
    sample = [_ref(task.storage, frames[i * len(frames) // count]) for i in range(count)]
    # The answers and the engine are the ones from the moment the user asked, not from now.
    spec = s.ProjectSpec.model_validate(task.job.params["spec"])
    result = engine_registry.advisor(task.job.params["advisor"]).suggest(spec, sample, task.ctx)

    def save(session: Session) -> None:
        session.get_one(ProjectRow, project_id).suggestions = result.model_dump(mode="json")

    return Outcome(f"{SIMULATED} suggestions", save=save)


# --------------------------------------------------------------------------- calibrate


def calibration_basis(session: Session, project_id: str, class_ids: list[str]) -> dict:
    """Everything a calibration depends on. When it differs from what was stored, the calibration is out of date."""
    seeds = session.execute(
        select(FrameRow.id, FrameRow.revision).where(
            FrameRow.project_id == project_id, FrameRow.is_seed, FrameRow.status.in_(HUMAN_DONE)
        )
    )
    classes = session.scalars(select(ClassRow).where(ClassRow.id.in_(class_ids), ClassRow.project_id == project_id))
    spec = s.ProjectSpec.model_validate(session.get_one(ProjectRow, project_id).spec)
    return {
        "engine": engine_registry.auto_labeler().name,
        "min_object_px": spec.min_object_px,
        "seeds": {frame_id: revision for frame_id, revision in seeds},
        "prompts": {c.id: c.prompts or [c.name] for c in classes},
    }


def still_calibrated(session: Session, project_id: str, basis: dict, class_ids: list[str]) -> bool:
    """Whether a calibration made on `basis` still holds for these classes. Classes deleted since do not count."""
    current = calibration_basis(session, project_id, class_ids)
    before = {k: v for k, v in basis["prompts"].items() if k in current["prompts"]}
    return current == {**basis, "prompts": before}


def run_calibration(task: Task) -> Outcome:
    project_id = task.job.project_id
    with task.db.read() as session:
        basis = calibration_basis(session, project_id, task.job.params["class_ids"])
        seed_ids = list(basis["seeds"])
        frames = session.scalars(select(FrameRow).where(FrameRow.id.in_(seed_ids)).order_by(FrameRow.index)).all()
        boxes: dict[str, list] = {frame.id: [] for frame in frames}
        for row in session.scalars(select(AnnotationRow).where(AnnotationRow.frame_id.in_(seed_ids))):
            boxes[row.frame_id].append((row.class_id, (row.x, row.y, row.w, row.h)))
    if not frames or not basis["prompts"]:
        raise JobFailed("Calibration needs at least one class and one labeled seed frame.")
    seeds = [Seed(_ref(task.storage, frame), boxes[frame.id]) for frame in frames]
    labeler = engine_registry.auto_labeler()
    results = calibrate(labeler, seeds, basis["prompts"], task.ctx, basis["min_object_px"])
    weak = any(r.verdict in ("poor", "no_examples") for r in results)
    calibration = s.Calibration(
        id=new_id(), project_id=project_id, engine=labeler.name, seed_frames=len(seeds), classes=results,
        recommendation="active_loop" if weak else "zero_shot", created_at=now(),
    )  # fmt: skip

    def save(session: Session) -> None:
        payload = calibration.model_dump(mode="json")
        session.add(CalibrationRow(id=calibration.id, project_id=project_id, payload=payload, basis=basis))

    return Outcome(f"{SIMULATED} calibration", result_id=calibration.id, save=save)


# --------------------------------------------------------------------------- autolabel


def open_to_engine(relabel_auto: bool):
    """SQL condition for frames a machine may write. Human work is protected three ways: by status, by the mark
    that a person once saved the boxes, and because an unlabeled seed is still waiting for a person."""
    wanted = [s.FrameStatus.unlabeled, *([s.FrameStatus.auto] if relabel_auto else [])]
    pending_seed = FrameRow.is_seed & (FrameRow.status == s.FrameStatus.unlabeled)
    return FrameRow.status.in_(wanted) & ~FrameRow.human_edited & ~pending_seed


def autolabel(task: Task) -> Outcome:
    params = task.job.params
    prompts, limits = params["prompts"], params["limits"]
    allowed = open_to_engine(params["relabel_auto"])
    calibrated = params["engine"] == s.AutoLabelEngine.zero_shot
    basis = params.get("basis")  # what the prompts and limits were measured on
    if calibrated and not basis:  # queued by database version 1, so there is no telling whether it still holds
        raise JobFailed("This job was queued by an older version of AL&T. Run calibration again.")

    def check_calibration(session: Session) -> None:
        """A person may change seeds, prompts or answers while this job waits or runs."""
        if calibrated and not still_calibrated(session, task.job.project_id, basis, list(prompts)):
            raise JobFailed(
                "Seeds, prompts or answers changed after this calibration, so labeling stopped. Run calibration again."
            )

    with task.db.read() as session:
        check_calibration(session)
        query = select(FrameRow).where(FrameRow.project_id == task.job.project_id, allowed).order_by(FrameRow.index)
        frames = session.scalars(query).all()
    labeler = engine_registry.auto_labeler()
    images = [_ref(task.storage, frame) for frame in frames]
    results = labeler.detect(images, prompts, min(limits.values(), default=0), task.ctx)
    written = 0
    for number, (frame, result) in enumerate(zip(frames, results, strict=True), start=1):
        task.ctx.check()
        found = [
            d
            for d in clean_detections(result.detections, frame.width, frame.height, params["min_object_px"])
            if d.class_id in limits and d.score >= limits[d.class_id]
        ]
        with task.db.write() as session:
            publishing(session, task.job.id, task.job.attempt)
            check_calibration(session)
            # A person may have got here first, so check again: still allowed, and still the revision we read.
            current = session.scalar(
                select(FrameRow).where(FrameRow.id == frame.id, FrameRow.revision == frame.revision, allowed)
            )
            if current is not None:
                _replace_auto_boxes(session, current, found, prompts, labeler.name)
                written += 1
        task.ctx.progress(number / len(frames), f"{SIMULATED} labels, frame {number} of {len(frames)}")
    return Outcome(f"{SIMULATED} labels on {_count(written, 'frame')}")


def _replace_auto_boxes(session: Session, frame: FrameRow, found: list, prompts: dict[str, str], engine: str) -> None:
    """Only classes this run looked for are replaced. Boxes of other classes stay as they are."""
    session.execute(
        delete(AnnotationRow).where(AnnotationRow.frame_id == frame.id, AnnotationRow.class_id.in_(prompts))
    )
    alive = set(session.scalars(select(ClassRow.id).where(ClassRow.project_id == frame.project_id)))
    others = session.scalars(select(AnnotationRow).where(AnnotationRow.frame_id == frame.id)).all()
    first = max((row.position for row in others), default=-1) + 1
    scores = [row.score for row in others if row.score is not None]
    for i, d in enumerate(d for d in found if d.class_id in alive):  # a class may be deleted meanwhile
        x, y, w, h = d.box
        session.add(
            AnnotationRow(
                frame_id=frame.id,
                class_id=d.class_id,
                position=first + i,
                x=x,
                y=y,
                w=w,
                h=h,
                source=s.AnnotationSource.auto.value,
                score=d.score,
                engine=engine,
            )  # fmt: skip
        )
        scores.append(d.score)
    frame.status = s.FrameStatus.auto.value
    frame.min_score = min(scores, default=None)
    frame.revision += 1


# --------------------------------------------------------------------------- train and predict


def train(task: Task) -> Outcome:
    run_id = task.job.params["run_id"]
    with task.db.read() as session:
        run = session.get_one(RunRow, run_id)
        config = s.TrainConfig.model_validate(run.config)
        snapshot, out_dir = task.storage.path(run.snapshot_path), task.storage.path(run.output_path)
    family = next(m.family for m in MODELS if m.id == config.model_id)
    trainer = engine_registry.trainer(family)
    with disk_errors():
        report = trainer.train(snapshot, config, out_dir, task.ctx)
    weights = next(a.name for a in report.artifacts if a.kind == "weights")
    previews = _previews(task, trainer, snapshot, report.evaluated_on, out_dir / weights)
    report = report.model_copy(update={"preview_frame_ids": [p.frame_id for p in previews]})

    def save(session: Session) -> None:
        row = session.get_one(RunRow, run_id)
        row.report = report.model_dump(mode="json")
        row.previews = {"items": [p.model_dump(mode="json") for p in previews]}

    return Outcome(f"{SIMULATED} training", result_id=run_id, save=save)


def _previews(task: Task, trainer, snapshot: Path, split: str, weights: Path) -> list[s.FramePrediction]:
    """Truth comes from the snapshot, so later edits do not change an old report."""
    data = json.loads((snapshot / f"{split}.json").read_text(encoding="utf-8"))
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    class_ids = [c["id"] for c in manifest["classes"]]
    images = data["images"][:PREVIEW_FRAMES]
    refs = [ImageRef(i["frame_id"], snapshot / "images" / i["file_name"], i["width"], i["height"]) for i in images]
    truth: dict[int, list[s.Annotation]] = {image["id"]: [] for image in images}
    for a in data["annotations"]:
        if a["image_id"] in truth:
            truth[a["image_id"]].append(
                s.Annotation(
                    id=str(a["id"]),
                    class_id=class_ids[a["category_id"]],
                    bbox=a["bbox"],
                    source=s.AnnotationSource.manual,
                    score=None,
                )  # fmt: skip
            )
    results = trainer.predict(weights, refs, PREVIEW_MIN_SCORE, task.ctx)
    return [
        s.FramePrediction(
            frame_id=ref.id,
            truth=truth[image["id"]],
            predicted=[
                s.PredictedBox(class_id=d.class_id, bbox=list(d.box), score=d.score)
                for d in clean_detections(result.detections, ref.width, ref.height)
            ],
        )
        for image, ref, result in zip(images, refs, results, strict=True)
    ]


def predict(task: Task) -> Outcome:
    """Drawing boxes on new media needs a real model (phase 2). Until then the upload comes back unchanged."""
    prediction_id = task.job.params["prediction_id"]
    task.ctx.check()

    def save(session: Session) -> None:
        row = session.get_one(PredictionRow, prediction_id)
        row.output_path = row.input_path

    return Outcome(f"{SIMULATED} prediction: no boxes are drawn", result_id=prediction_id, save=save)


TASKS: dict[str, Callable[[Task], Outcome]] = {
    s.JobKind.extract: extract,
    s.JobKind.suggest: suggest,
    s.JobKind.calibrate: run_calibration,
    s.JobKind.autolabel: autolabel,
    s.JobKind.train: train,
    s.JobKind.predict: predict,
}
