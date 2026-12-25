"""Tune zero-shot prompts and thresholds against the user's seed labels.

Engine-independent: works with any AutoLabeler.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .engines import AutoLabeler, Box, Detection, ImageRef, JobContext
from .rules import clean_detections
from .schemas import ClassCalibration

IOU_MATCH = 0.5
MIN_SCORE = 0.05  # detect low, then pick the threshold here
GOOD_F1 = 0.7
WEAK_F1 = 0.4


@dataclass(frozen=True)
class Seed:
    image: ImageRef
    boxes: list[tuple[str, Box]]  # (class_id, box)


@dataclass(frozen=True)
class _Best:
    threshold: float
    precision: float
    recall: float
    f1: float


def iou(a: Box, b: Box) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / (a[2] * a[3] + b[2] * b[3] - inter)


def best_threshold(truth: Mapping[str, list[Box]], detections: Mapping[str, list[Detection]]) -> _Best:
    """Threshold with the highest F1 for one class. Keys are image ids."""
    total = sum(len(boxes) for boxes in truth.values())
    ranked = sorted(((d.score, image_id, d.box) for image_id, ds in detections.items() for d in ds), reverse=True)
    unmatched = {image_id: list(boxes) for image_id, boxes in truth.items()}
    best = _Best(threshold=0.5, precision=0.0, recall=0.0, f1=0.0)
    hits = 0
    for seen, (score, image_id, box) in enumerate(ranked, start=1):
        candidates = unmatched.get(image_id, [])
        match = max(candidates, key=lambda t: iou(t, box), default=None)
        if match is not None and iou(match, box) >= IOU_MATCH:
            candidates.remove(match)
            hits += 1
        if seen < len(ranked) and ranked[seen][0] == score:
            continue  # a threshold cannot separate equal scores
        precision, recall = hits / seen, hits / total if total else 0.0
        f1 = 2 * precision * recall / (precision + recall) if hits else 0.0
        if f1 > best.f1:
            best = _Best(threshold=score, precision=precision, recall=recall, f1=f1)
    return best


def calibrate(
    labeler: AutoLabeler,
    seeds: Sequence[Seed],
    prompts: Mapping[str, Sequence[str]],
    ctx: JobContext,
    min_object_px: int = 1,
) -> list[ClassCalibration]:
    """Try each class's candidate prompts (class_id -> prompts, best guess first) and keep the best.

    A detector that reads all prompts as one text scores them differently in other company. So the winners are
    measured once more together, exactly as auto-label will run them, and those are the numbers returned.
    """
    truth = {
        class_id: {seed.image.id: [box for cid, box in seed.boxes if cid == class_id] for seed in seeds}
        for class_id in prompts
    }

    def measure(tried: Mapping[str, str]) -> dict[str, _Best]:
        found: dict[str, dict[str, list[Detection]]] = {class_id: {} for class_id in tried}
        results = labeler.detect([seed.image for seed in seeds], tried, MIN_SCORE, ctx)
        for seed, result in zip(seeds, results, strict=True):
            for d in clean_detections(result.detections, seed.image.width, seed.image.height, min_object_px):
                found[d.class_id].setdefault(result.image_id, []).append(d)
        return {class_id: best_threshold(truth[class_id], found[class_id]) for class_id in tried}

    best: dict[str, tuple[str, _Best]] = {}
    rounds = max((len(options) for options in prompts.values()), default=0)
    for i in range(rounds):
        ctx.check()
        ctx.progress(i / (rounds + 1), f"Trying prompt {i + 1} of {rounds}")
        tried = {class_id: options[i] for class_id, options in prompts.items() if i < len(options)}
        for class_id, score in measure(tried).items():
            if class_id not in best or score.f1 > best[class_id][1].f1:
                best[class_id] = (tried[class_id], score)
    winners = {class_id: prompt for class_id, (prompt, _) in best.items()}
    if rounds > 1:
        ctx.check()
        ctx.progress(rounds / (rounds + 1), "Checking the best prompts together")
        final = measure(winners)
    else:
        final = {class_id: score for class_id, (_, score) in best.items()}
    return [_summary(class_id, prompt, final[class_id], truth[class_id]) for class_id, prompt in winners.items()]


def _summary(class_id: str, prompt: str, score: _Best, truth: Mapping[str, list[Box]]) -> ClassCalibration:
    seed_boxes = sum(len(boxes) for boxes in truth.values())
    if not seed_boxes:
        return ClassCalibration(
            class_id=class_id, prompt=prompt, threshold=0.5, precision=None, recall=None, f1=None,
            seed_boxes=0, verdict="no_examples",
        )  # fmt: skip
    verdict = "good" if score.f1 >= GOOD_F1 else "weak" if score.f1 >= WEAK_F1 else "poor"
    return ClassCalibration(
        class_id=class_id, prompt=prompt, threshold=score.threshold, precision=score.precision,
        recall=score.recall, f1=score.f1, seed_boxes=seed_boxes, verdict=verdict,
    )  # fmt: skip
