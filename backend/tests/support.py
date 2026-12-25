"""Shared by the tests: small synthetic media, and a real service whose jobs run inside the test."""

from __future__ import annotations

import io
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from alt import job_runner
from alt import schemas as s
from alt.jobs import FINISHED, claim
from alt.real_service import RealService

SIZE = (320, 240)


def picture(seed: int, size: tuple[int, int] = SIZE) -> np.ndarray:
    """Large random blocks: clearly different per seed, and still different after video compression."""
    blocks = np.random.default_rng(seed).integers(0, 255, (6, 8, 3), np.uint8)
    return cv2.resize(blocks, size, interpolation=cv2.INTER_NEAREST)


def write_video(path: Path, scenes: list[int], fps: int = 10, frames_per_scene: int = 10) -> Path:
    """Each scene is a still picture of one second, so sampling at 2 fps gives one near-duplicate per scene."""
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, SIZE)
    assert writer.isOpened()
    for seed in scenes:
        for _ in range(frames_per_scene):
            writer.write(picture(seed))
    writer.release()
    return path


PERSON = (12, 32)  # width and height, like a person of 144 pixels tall in a 1080p picture


def person_at(second: int) -> tuple[int, int]:
    return 20 + 35 * second, 130


def write_fixed_camera(path: Path, seconds: int, fps: int = 10) -> Path:
    """The same view all the time. It is empty for one second, then somebody small walks through it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, SIZE)
    assert writer.isOpened()
    for second in range(seconds):
        view = picture(1)
        if second:
            (x, y), (w, h) = person_at(second), PERSON
            view[y : y + h, x : x + w] = 255 - view[y : y + h, x : x + w]
        for _ in range(fps):
            writer.write(view)
    writer.release()
    return path


def jpeg(seed: int = 0, size: tuple[int, int] = SIZE, **options) -> bytes:
    buffer = io.BytesIO()
    Image.fromarray(picture(seed, size)).save(buffer, "JPEG", **options)
    return buffer.getvalue()


def drain(service: RealService) -> list[s.Job]:
    """What the worker does, without its processes."""
    done = []
    while True:
        with service.db.write() as session:
            job = claim(session)
        if job is None:
            return done
        job_runner.run(service.db, service.storage, job.id, job.attempt)
        done.append(service.get_job(job.id))


def back_to_version_1(session) -> None:
    """Give the database the trash table and version number of commit b717a32."""
    run = session.connection().exec_driver_sql
    run("DROP TABLE trash")
    run("CREATE TABLE trash (id INTEGER NOT NULL PRIMARY KEY, path VARCHAR NOT NULL, after DATETIME NOT NULL)")
    run("CREATE INDEX ix_trash_after ON trash (after)")
    run("PRAGMA user_version = 1")


def wait_for(condition, seconds: float = 30, what: str = "condition"):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = condition()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def wait_job(service: RealService, job_id: str, seconds: float = 30) -> s.Job:
    def finished():
        job = service.get_job(job_id)
        return job if job.status in FINISHED else None

    return wait_for(finished, seconds, "the job to finish")


def add_images(service: RealService, project_id: str, count: int, start: int = 0) -> list[s.Frame]:
    for i in range(count):
        service.add_asset(project_id, f"{start + i}.jpg", io.BytesIO(jpeg(start + i)))
    service.start_extract(project_id, s.ExtractRequest())
    [job] = drain(service)
    assert job.status == "succeeded", job
    return frames(service, project_id)


def frames(service: RealService, project_id: str, **filters) -> list[s.Frame]:
    options = {"status": None, "is_seed": None, "class_id": None, "sort": "index", "offset": 0, "limit": 500}
    return service.list_frames(project_id, **(options | filters)).items


def save(service: RealService, frame: s.Frame, class_id: str, *boxes: list[float]) -> s.AnnotationSet:
    revision = service.get_frame(frame.id).revision
    items = [s.AnnotationIn(class_id=class_id, bbox=box) for box in boxes]
    return service.save_annotations(frame.id, s.AnnotationSave(revision=revision, items=items))
