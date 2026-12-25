"""Rules about boxes and frame status. Pure functions, shared by the services, the worker and calibration."""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable
from pathlib import PurePosixPath

from . import schemas as s
from .engines import Box, Detection
from .service import Conflict, Invalid

EDGE_TOLERANCE = 0.5  # pixels a hand-drawn box may stick out through rounding
HUMAN_DONE = (s.FrameStatus.labeled, s.FrameStatus.reviewed)

_REVIEW = {
    ("auto", "accept"): s.FrameStatus.reviewed,
    ("auto", "reject"): s.FrameStatus.rejected,
    ("reviewed", "reopen"): s.FrameStatus.auto,
    ("rejected", "reopen"): s.FrameStatus.auto,
    ("rejected", "accept"): s.FrameStatus.reviewed,
}


def after_review(status: str, action: str) -> s.FrameStatus:
    """The status diagram of docs/ARCHITECTURE.md. Anything not in it is refused."""
    if status in (s.FrameStatus.unlabeled, s.FrameStatus.labeled):
        raise Conflict("Only auto-labeled frames can be reviewed")
    target = _REVIEW.get((status, action))
    if target is None:
        raise Conflict(f"This frame is already {'waiting for review' if status == 'auto' else status}. Reload it.")
    return target


def clip(box: Iterable[float], width: int, height: int) -> Box | None:
    """The part of the box inside the image, or None when nothing is left."""
    x, y, w, h = box
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        return None
    x0, y0 = max(x, 0.0), max(y, 0.0)
    w, h = min(x + w, width) - x0, min(y + h, height) - y0
    return (x0, y0, w, h) if w > 0 and h > 0 else None


def clean_detections(
    detections: Iterable[Detection], width: int, height: int, min_object_px: int = 1
) -> list[Detection]:
    """What an engine's raw output goes through, in calibration and in auto-label alike."""
    kept = []
    for d in detections:
        box = clip(d.box, width, height)
        if box is not None and min(box[2], box[3]) >= min_object_px and 0 <= d.score <= 1:
            kept.append(Detection(d.class_id, box, d.score))
    return kept


def check_saved_items(
    items: list[s.AnnotationIn], width: int, height: int, classes: Collection[str]
) -> list[s.AnnotationIn]:
    """Validate boxes a person sent. Nothing is written when this raises."""
    ids = [item.id for item in items if item.id]
    if len(ids) != len(set(ids)):
        raise Invalid("The same box was sent twice")
    checked = []
    for item in items:
        if item.class_id not in classes:
            raise Invalid("That class is not in this project")
        x, y, w, h = item.bbox
        # Written so that NaN fails it too.
        if not (
            x >= -EDGE_TOLERANCE
            and y >= -EDGE_TOLERANCE
            and x + w <= width + EDGE_TOLERANCE
            and y + h <= height + EDGE_TOLERANCE
        ):
            raise Invalid("A box is outside the image")
        if x >= 0 and y >= 0 and x + w <= width and y + h <= height:
            checked.append(item)
            continue
        inside = clip(item.bbox, width, height)
        if inside is None:
            raise Invalid("A box is outside the image")
        checked.append(item.model_copy(update={"bbox": list(inside)}))
    return checked


def merged_source(old_source: str | None) -> s.AnnotationSource:
    """Source of a box a person drew or changed."""
    if old_source is None or old_source == s.AnnotationSource.manual:
        return s.AnnotationSource.manual
    return s.AnnotationSource.corrected


def display_name(filename: str) -> str:
    """The bare file name, whichever kind of path the browser sent."""
    return PurePosixPath(filename.replace("\\", "/")).name or "upload"
