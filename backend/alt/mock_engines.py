"""Fake engines and fake CCTV scenes, for developing without a GPU.

A scene's true boxes are saved next to the image as `<name>.truth.json`; the
fake labeler reads them back with noise, so its output lines up with the picture.
"""

from __future__ import annotations

import json
import random
import time
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image, ImageDraw

from . import schemas as s
from .engines import Advisor, AutoLabeler, Box, Detection, ImageDetections, ImageRef, JobContext, Trainer

WIDTH, HEIGHT = 1280, 720
KINDS = {"person": (46, 118), "helmet": (30, 24), "forklift": (190, 150)}
PAINT = {"person": "#4b6a88", "helmet": "#e8c33a", "forklift": "#c9702b"}


def draw_scene(path: Path, seed: int, label: str) -> None:
    rng = random.Random(seed)
    night = seed % 4 == 3
    image = Image.new("RGB", (WIDTH, HEIGHT), "#22262b" if night else "#8d9296")
    draw = ImageDraw.Draw(image)
    draw.polygon([(0, HEIGHT), (WIDTH, HEIGHT), (900, 260), (380, 260)], fill="#34393f" if night else "#a9aeb1")
    for x in range(0, WIDTH, 160):
        draw.rectangle([x + 12, 60, x + 130, 230], fill="#2c3238" if night else "#74797d")

    truth: list[tuple[str, Box]] = []
    for _ in range(rng.randint(0, 2)):
        truth.append(("forklift", _place(rng, "forklift")))
    for _ in range(rng.randint(1, 5)):
        x, y, w, h = _place(rng, "person")
        truth.append(("person", (x, y, w, h)))
        if rng.random() < 0.7:
            truth.append(("helmet", (x + w * 0.2, y - h * 0.04, w * 0.6, h * 0.18)))
    for kind, (x, y, w, h) in truth:
        shape = draw.ellipse if kind == "helmet" else draw.rectangle
        shape([x, y, x + w, y + h], fill=PAINT[kind], outline="#101214", width=2)
    draw.text((20, 16), label, fill="white", font_size=22)
    image.save(path, quality=85)
    _truth_path(path).write_text(json.dumps(truth), encoding="utf-8")


def _place(rng: random.Random, kind: str) -> Box:
    w, h = KINDS[kind]
    y = rng.uniform(270, HEIGHT - 260)
    scale = 0.7 + (y - 270) / 380
    return (rng.uniform(40, WIDTH - 260), y, w * scale, h * scale)


def _truth_path(path: Path) -> Path:
    return path.with_suffix(".truth.json")


def read_truth(path: Path) -> list[tuple[str, Box]]:
    """Empty for images uploaded by the user."""
    file = _truth_path(path)
    return [(kind, tuple(box)) for kind, box in json.loads(file.read_text(encoding="utf-8"))] if file.exists() else []


class MockAutoLabeler(AutoLabeler):
    """Finds a kind when a prompt mentions it. `helmet` is deliberately unreliable."""

    name = "mock"

    def __init__(self, seconds_per_image: float = 0.0):
        self.seconds_per_image = seconds_per_image

    def detect(
        self, images: Sequence[ImageRef], prompts: Mapping[str, str], min_score: float, ctx: JobContext
    ) -> Iterator[ImageDetections]:
        for image in images:
            ctx.check()
            time.sleep(self.seconds_per_image)
            found = []
            for class_id, prompt in prompts.items():
                rng = random.Random(f"{image.id}:{prompt}")
                for kind, box in read_truth(image.path):
                    if kind in prompt.lower() and rng.random() > (0.45 if kind == "helmet" else 0.05):
                        found.append(Detection(class_id, _jitter(rng, box), round(rng.uniform(0.45, 0.97), 3)))
                if rng.random() < 0.15:
                    box = (rng.uniform(0, 1000), rng.uniform(100, 500), 80.0, 90.0)
                    found.append(Detection(class_id, box, round(rng.uniform(0.1, 0.5), 3)))
            yield ImageDetections(image.id, [d for d in found if d.score >= min_score])


class MockAdvisor(Advisor):
    """Hands back the objects from the interview. It looks at no picture, and says so."""

    name = "mock"

    def suggest(self, spec: s.ProjectSpec, images: Sequence[ImageRef], ctx: JobContext) -> s.SuggestionResult:
        ctx.check()
        note = "Simulated suggestion: no picture was looked at."
        wanted = spec.objects or [s.ObjectSpec(name="person")]
        return s.SuggestionResult(
            engine="mock",
            sampled_frames=len(images),
            classes=[
                s.ClassSuggestion(
                    name=item.name,
                    description=f"{item.description} {note}".strip(),
                    prompts=[item.name],
                    seen_in_frames=0,
                    recommended=bool(spec.objects),
                )  # fmt: skip
                for item in wanted
            ],
            labeling_guide=(
                "- Draw each box as tight to the object as you can.\n"
                "- Label **every** object of the chosen classes, including small ones in the background."
            ),
            created_at=datetime.now(UTC),
        )


class MockTrainer(Trainer):
    """Reads a real snapshot, then invents a training curve. The files it writes are placeholders."""

    def __init__(self, family: str, seconds_per_epoch: float = 0.05):
        self.family = family
        self.seconds_per_epoch = seconds_per_epoch

    def train(self, snapshot: Path, config: s.TrainConfig, out_dir: Path, ctx: JobContext) -> s.RunReport:
        manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
        run_id, classes = manifest["run_id"], manifest["classes"]
        rng, best = random.Random(run_id), s.EpochMetric(epoch=1, epochs=config.epochs, map50=0, map50_95=0)
        for epoch in range(1, config.epochs + 1):
            ctx.check()
            time.sleep(self.seconds_per_epoch)
            done = 1 - 0.94 ** (epoch * 60 / config.epochs)
            metric = s.EpochMetric(
                epoch=epoch, epochs=config.epochs,
                train_loss=round(2.4 - 1.9 * done + rng.uniform(-0.04, 0.04), 4),
                val_loss=round(2.6 - 1.7 * done + rng.uniform(-0.07, 0.07), 4),
                map50=round(max(0.0, 0.88 * done + rng.uniform(-0.02, 0.02)), 4),
                map50_95=round(max(0.0, 0.61 * done + rng.uniform(-0.02, 0.02)), 4),
                lr=round(1e-4 * (1 - 0.9 * epoch / config.epochs), 8),
            )  # fmt: skip
            best = max(best, metric, key=lambda m: m.map50_95 or 0)
            ctx.metric(metric)
            ctx.progress(epoch / config.epochs, f"Simulated training, epoch {epoch} of {config.epochs}")

        scored = "test" if "test" in manifest["splits"] else "val"
        truth = json.loads((snapshot / f"{scored}.json").read_text(encoding="utf-8"))["annotations"]
        support = [sum(a["category_id"] == c["index"] for a in truth) for c in classes]
        aps = [round(rng.uniform(0.7, 0.95), 3) for _ in classes]
        size = len(classes) + 1
        matrix = [[rng.randint(30, 80) if i == j else rng.randint(0, 6) for j in range(size)] for i in range(size)]
        matrix[-1][-1] = 0  # background predicted as background is not counted
        out_dir.mkdir(parents=True, exist_ok=True)
        artifacts = []
        for name, kind in (("best.pt", "weights"), ("best.onnx", "onnx"), ("train.log", "log")):
            path = out_dir / name
            path.write_text("Placeholder from the simulated trainer. This is not a trained model.\n", encoding="utf-8")
            url = f"/api/runs/{run_id}/artifacts/{name}"
            artifacts.append(s.Artifact(name=name, kind=kind, size_bytes=path.stat().st_size, url=url))
        return s.RunReport(
            run_id=run_id, evaluated_on=scored, best_epoch=best.epoch,
            map50=best.map50 or 0, map50_95=best.map50_95 or 0,
            precision=round(sum(aps) / len(aps) - 0.02, 3), recall=round(sum(aps) / len(aps) - 0.06, 3),
            per_class=[
                s.ClassMetric(
                    class_id=c["id"], name=c["name"], precision=round(ap - 0.02, 3), recall=round(ap - 0.06, 3),
                    ap50=ap, ap50_95=round(ap * 0.68, 3), support=n,
                    pr_curve=[(r / 20, round(max(0.0, 1 - (r / 20) ** (ap * 9)), 3)) for r in range(21)],
                )  # fmt: skip
                for c, ap, n in zip(classes, aps, support, strict=True)
            ],
            confusion=s.ConfusionMatrix(labels=[c["name"] for c in classes] + ["background"], matrix=matrix),
            artifacts=artifacts,
            preview_frame_ids=[],
        )  # fmt: skip

    def predict(
        self, weights: Path, images: Sequence[ImageRef], min_score: float, ctx: JobContext
    ) -> Iterator[ImageDetections]:
        """Finds nothing: a placeholder has not learned anything."""
        for image in images:
            ctx.check()
            yield ImageDetections(image.id)


def _jitter(rng: random.Random, box: Box) -> Box:
    x, y, w, h = box
    return (
        round(x + rng.uniform(-0.05, 0.05) * w, 1),
        round(y + rng.uniform(-0.05, 0.05) * h, 1),
        round(w * rng.uniform(0.95, 1.05), 1),
        round(h * rng.uniform(0.95, 1.05), 1),
    )
