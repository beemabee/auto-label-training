"""Interfaces for the heavy parts. Implementations live in:

- alt/autolabel/  AutoLabeler  (Grounding DINO, later YOLOE)
- alt/training/   Trainer      (YOLO, RF-DETR, Faster R-CNN)
- alt/advisor/    Advisor      (Claude API, local Florence-2)

Rules for implementations
- Import torch and friends inside methods, never at module import: the API
  process and the test suite must load without a GPU stack.
- Each job runs in its own subprocess, so freeing VRAM means exiting.
- Call `ctx.check()` at least once per batch; it raises `JobCanceled`.
- Windows is the target: use pathlib, and never rely on fork.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .schemas import EpochMetric, ProjectSpec, RunReport, SuggestionResult, TrainConfig

Box = tuple[float, float, float, float]  # x, y, w, h in pixels of the original image


class JobCanceled(Exception):
    pass


@dataclass
class JobContext:
    """How an engine reports back. The worker turns these calls into job events."""

    on_progress: Callable[[float, str], None] = lambda fraction, message: None
    on_metric: Callable[[EpochMetric], None] = lambda metric: None
    is_canceled: Callable[[], bool] = lambda: False

    def progress(self, fraction: float, message: str = "") -> None:
        self.on_progress(min(max(fraction, 0.0), 1.0), message)

    def metric(self, metric: EpochMetric) -> None:
        self.on_metric(metric)

    def check(self) -> None:
        if self.is_canceled():
            raise JobCanceled


@dataclass(frozen=True)
class ImageRef:
    id: str  # frame id
    path: Path
    width: int
    height: int


@dataclass(frozen=True)
class Detection:
    class_id: str
    box: Box
    score: float


@dataclass(frozen=True)
class ImageDetections:
    image_id: str
    detections: list[Detection] = field(default_factory=list)


class AutoLabeler(ABC):
    """Finds objects from text prompts. Tuning against seeds is generic: see calibration.py."""

    name: str

    @abstractmethod
    def detect(
        self,
        images: Sequence[ImageRef],
        prompts: Mapping[str, str],
        min_score: float,
        ctx: JobContext,
    ) -> Iterator[ImageDetections]:
        """Yield one result per image, in order. `prompts` maps class_id -> text."""


class Trainer(ABC):
    family: str

    @abstractmethod
    def train(self, snapshot: Path, config: TrainConfig, out_dir: Path, ctx: JobContext) -> RunReport:
        """Train on a dataset snapshot (docs/DATASET_FORMAT.md) and evaluate the best epoch.

        Must write best weights and best.onnx to `out_dir`, and call `ctx.metric` once per epoch.
        """

    @abstractmethod
    def predict(
        self, weights: Path, images: Sequence[ImageRef], min_score: float, ctx: JobContext
    ) -> Iterator[ImageDetections]:
        """Used for previews, trying new media, and the active loop."""


class Advisor(ABC):
    name: str

    @abstractmethod
    def suggest(self, spec: ProjectSpec, images: Sequence[ImageRef], ctx: JobContext) -> SuggestionResult:
        """Suggest classes, prompts, follow-up questions and a labeling guide."""
