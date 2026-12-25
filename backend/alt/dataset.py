"""Frozen copies of labeled frames: training snapshots (docs/DATASET_FORMAT.md) and export archives."""

from __future__ import annotations

import json
import os
import random
import shutil
import zipfile
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from . import schemas as s
from .db import AnnotationRow, ClassRow, FrameRow, now
from .rules import HUMAN_DONE
from .service import Conflict, Invalid

SPLITS = ("train", "val", "test")


@dataclass(frozen=True)
class Item:
    """One frame as it was when it was selected."""

    id: str
    index: int
    asset_id: str
    timestamp_s: float | None
    path: str
    width: int
    height: int
    boxes: list[s.Annotation]


@dataclass(frozen=True)
class Selection:
    classes: list[tuple[str, str]]  # (id, name); the position is the training index
    items: list[Item]

    def index_of(self) -> dict[str, int]:
        return {class_id: i for i, (class_id, _) in enumerate(self.classes)}


def trainable(include_auto_above: float | None = None):
    """SQL condition for frames that may be trained on."""
    done = FrameRow.status.in_(HUMAN_DONE)
    if include_auto_above is None:
        return done
    return or_(done, and_(FrameRow.status == s.FrameStatus.auto, FrameRow.min_score >= include_auto_above))


def select_frames(
    session: Session,
    project_id: str,
    class_ids: Collection[str] | None = None,
    include_auto_above: float | None = None,
) -> Selection:
    """Read everything in the caller's transaction, so frames, boxes and classes belong together."""
    rows = session.scalars(select(ClassRow).where(ClassRow.project_id == project_id).order_by(ClassRow.position)).all()
    if class_ids is not None and set(class_ids) - {row.id for row in rows}:
        raise Invalid("class_ids names a class that is not in this project")
    classes = [(row.id, row.name) for row in rows if class_ids is None or row.id in class_ids]
    if not classes:
        raise Conflict("Add at least one class first")
    chosen = {class_id for class_id, _ in classes}
    condition = and_(FrameRow.project_id == project_id, trainable(include_auto_above))
    boxes: dict[str, list[s.Annotation]] = {}
    query = select(AnnotationRow).join(FrameRow).where(condition).order_by(AnnotationRow.position)
    for row in session.scalars(query):
        if row.class_id in chosen:
            boxes.setdefault(row.frame_id, []).append(annotation(row))
    frames = session.scalars(select(FrameRow).where(condition).order_by(FrameRow.index))
    items = [
        Item(f.id, f.index, f.asset_id, f.timestamp_s, f.path, f.width, f.height, boxes.get(f.id, [])) for f in frames
    ]
    return Selection(classes, items)


def annotation(row: AnnotationRow) -> s.Annotation:
    return s.Annotation(
        id=row.id, class_id=row.class_id, bbox=[row.x, row.y, row.w, row.h],
        source=s.AnnotationSource(row.source), score=row.score,
    )  # fmt: skip


# --------------------------------------------------------------------------- split


def split_items(items: Sequence[Item], config: s.SplitConfig, seed: int) -> dict[str, list[Item]]:
    """Whole groups go to one split. Refuses a split that cannot give a meaningful score."""
    groups: dict[object, list[Item]] = {}
    for item in items:
        if config.strategy == "random" or item.timestamp_s is None:
            key: object = item.id
        else:
            key = (item.asset_id, int(item.timestamp_s // config.segment_seconds))
        groups.setdefault(key, []).append(item)
    order = list(groups.values())
    random.Random(seed).shuffle(order)

    wanted = {"test": config.test, "val": config.val}
    required = [name for name, ratio in wanted.items() if ratio > 0]
    if len(order) < len(required) + 1:
        advice = (
            "Label frames from more moments, use shorter segments, or choose the random split."
            if config.strategy == "by_segment"
            else "Label more frames."
        )
        raise Conflict(
            f"Training needs {len(required) + 1} separate groups of frames for its splits, "
            f"but there are only {len(order)}. {advice}"
        )
    result: dict[str, list[Item]] = {name: [] for name in SPLITS}
    for position, name in enumerate(required):
        target = len(items) * wanted[name]
        still_needed = len(required) - position  # one group each for the later splits and for train
        result[name] += order.pop()
        while len(order) > still_needed:
            size = len(result[name])
            if abs(size + len(order[-1]) - target) >= abs(size - target):
                break
            result[name] += order.pop()
    for group in order:
        result["train"] += group
    for name in ("train", *required):
        if not any(item.boxes for item in result[name]):
            raise Conflict(
                f"The {name} split would have no boxes at all. Label more frames that contain objects, "
                f"or change the split settings."
            )
    return {name: sorted(part, key=lambda item: item.index) for name, part in result.items()}


# --------------------------------------------------------------------------- snapshot


def _coco(items: Sequence[Item], selection: Selection, names: dict[str, str]) -> dict:
    index_of = selection.index_of()
    images, annotations = [], []
    for number, item in enumerate(items, start=1):
        images.append(
            {"id": number, "file_name": names[item.id], "frame_id": item.id, "width": item.width, "height": item.height}
        )
        for box in item.boxes:
            annotations.append(
                {
                    "id": len(annotations) + 1,
                    "image_id": number,
                    "category_id": index_of[box.class_id],
                    "bbox": box.bbox,
                    "area": box.bbox[2] * box.bbox[3],
                    "iscrowd": 0,
                }
            )
    categories = [{"id": i, "name": name} for i, (_, name) in enumerate(selection.classes)]
    return {"images": images, "annotations": annotations, "categories": categories}


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def _link(source: Path, target: Path) -> None:
    """A hard link costs no space and keeps the picture when the original is deleted. Frames are never rewritten."""
    try:
        os.link(source, target)
    except FileNotFoundError:
        raise
    except OSError:  # the disk does not support links, e.g. exFAT
        shutil.copyfile(source, target)


def write_snapshot(
    root: Path, out_dir: Path, run_id: str, selection: Selection, splits: dict[str, list[Item]], config: s.TrainConfig
) -> None:
    images = out_dir / "images"
    images.mkdir(parents=True)
    names = {item.id: f"{item.id}.jpg" for part in splits.values() for item in part}
    for part in splits.values():
        for item in part:
            _link(root / item.path, images / names[item.id])
    for name, part in splits.items():
        if part:
            _write_json(out_dir / f"{name}.json", _coco(part, selection, names))
    split = config.split
    manifest = {
        "format": 1,
        "run_id": run_id,
        "created_at": now().isoformat(),
        "classes": [{"index": i, "id": id_, "name": name} for i, (id_, name) in enumerate(selection.classes)],
        "splits": {name: len(part) for name, part in splits.items() if part},
        "split": {"strategy": split.strategy, "segment_seconds": split.segment_seconds, "seed": config.seed},
    }
    _write_json(out_dir / "manifest.json", manifest)


# --------------------------------------------------------------------------- export


def write_export(root: Path, target: Path, selection: Selection, fmt: Literal["coco", "yolo"]) -> None:
    """COCO boxes are [x, y, w, h] in pixels, YOLO boxes are centre and size as a fraction of the image."""
    names = {item.id: f"{item.index:06d}.jpg" for item in selection.items}
    # Frames are JPEG already, so compressing them again only costs time.
    with zipfile.ZipFile(target, "x", zipfile.ZIP_STORED) as archive:
        for item in selection.items:
            archive.write(root / item.path, f"images/{names[item.id]}")
        if fmt == "coco":
            text = json.dumps(_coco(selection.items, selection, names), ensure_ascii=False)
            archive.writestr("annotations.json", text)
            return
        index_of = selection.index_of()
        for item in selection.items:
            lines = []
            for box in item.boxes:
                x, y, w, h = box.bbox
                centre = ((x + w / 2) / item.width, (y + h / 2) / item.height, w / item.width, h / item.height)
                lines.append(f"{index_of[box.class_id]} " + " ".join(f"{v:.6f}" for v in centre) + "\n")
            # A background frame gets an empty file, which is how YOLO knows it was checked.
            archive.writestr(f"labels/{names[item.id].removesuffix('.jpg')}.txt", "".join(lines))
        classes = "".join(f"  {i}: {json.dumps(name)}\n" for i, (_, name) in enumerate(selection.classes))
        archive.writestr(
            "data.yaml",
            "# Not split: make your own train and val sets before training.\n"
            f"path: .\ntrain: images\nval: images\nnames:\n{classes}",
        )
