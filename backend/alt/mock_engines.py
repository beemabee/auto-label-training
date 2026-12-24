"""Fake engines and fake CCTV scenes, for developing without a GPU.

A scene's true boxes are saved next to the image as `<name>.truth.json`; the
fake labeler reads them back with noise, so its output lines up with the picture.
"""

from __future__ import annotations

import json
import random
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

from PIL import Image, ImageDraw

from .engines import AutoLabeler, Box, Detection, ImageDetections, ImageRef, JobContext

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


def _jitter(rng: random.Random, box: Box) -> Box:
    x, y, w, h = box
    return (
        round(x + rng.uniform(-0.05, 0.05) * w, 1),
        round(y + rng.uniform(-0.05, 0.05) * h, 1),
        round(w * rng.uniform(0.95, 1.05), 1),
        round(h * rng.uniform(0.95, 1.05), 1),
    )
