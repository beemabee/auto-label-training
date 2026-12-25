"""API contract. Every request/response body in AL&T is defined here.

Changing this file changes the contract: re-run `python -m alt.export_openapi`
and update the frontend types in the same change.

Conventions
- ids are opaque strings.
- bbox is [x, y, w, h] in pixels of the ORIGINAL frame, origin top-left (COCO style).
- scores and progress are 0..1.
- datetimes are ISO 8601 with timezone.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, TypeVar

from pydantic import BaseModel, Field, model_validator

T = TypeVar("T")
Score = Annotated[float, Field(ge=0, le=1)]


class ErrorBody(BaseModel):
    code: str = Field(description="Stable machine-readable code, e.g. not_found, conflict, invalid")
    message: str = Field(description="Human-readable message, safe to show in the UI")


class Page[T](BaseModel):
    items: list[T]
    total: int
    offset: int
    limit: int


# --------------------------------------------------------------------------- system


class GpuInfo(BaseModel):
    name: str
    vram_total_mb: int
    vram_used_mb: int


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    mode: Literal["mock", "real"]
    gpu: GpuInfo | None = Field(description="null when no CUDA device is visible")
    advisor: Literal["claude", "local", "mock"] = Field(
        description="Which engine answers object suggestions. 'claude' sends sample frames to the Claude API."
    )


# --------------------------------------------------------------------------- projects & interview


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None


class ProjectCounts(BaseModel):
    assets: int = 0
    frames: int = 0
    seeds: int = 0
    unlabeled: int = 0
    labeled: int = 0
    auto: int = 0
    reviewed: int = 0
    rejected: int = 0


class Project(BaseModel):
    id: str
    name: str
    description: str
    created_at: datetime
    updated_at: datetime
    counts: ProjectCounts
    cover_frame_id: str | None = None


class Goal(StrEnum):
    detection = "detection"
    counting = "counting"
    ppe = "ppe"
    intrusion = "intrusion"
    other = "other"


class DeployTarget(StrEnum):
    undecided = "undecided"
    edge = "edge"
    server_gpu = "server_gpu"
    cpu = "cpu"


class Priority(StrEnum):
    speed = "speed"
    balanced = "balanced"
    accuracy = "accuracy"


class ObjectSpec(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", description="What counts as this object, and what does not")


class ProjectSpec(BaseModel):
    """Answers of the interview form. Question ids equal these field names."""

    goal: Goal = Goal.detection
    goal_note: str = ""
    objects: list[ObjectSpec] = []
    label_occluded: bool = True
    label_truncated: bool = True
    min_object_px: int = Field(default=12, ge=1, description="Ignore objects whose shorter side is smaller")
    lighting: list[Literal["day", "night", "ir", "indoor"]] = []
    camera_angle: Literal["mixed", "overhead", "high_angle", "eye_level"] = "mixed"
    deploy_target: DeployTarget = DeployTarget.undecided
    target_fps: int | None = Field(default=None, ge=1)
    priority: Priority = Priority.balanced
    follow_up_answers: dict[str, str] = Field(default={}, description="FollowUpQuestion.id -> answer")


class QuestionOption(BaseModel):
    value: str
    label: str


class InterviewQuestion(BaseModel):
    id: str = Field(description="Field name in ProjectSpec")
    title: str
    help: str = ""
    type: Literal["single", "multi", "text", "number", "bool", "objects"]
    options: list[QuestionOption] = []
    required: bool = False


class FollowUpQuestion(BaseModel):
    id: str
    question: str
    why: str = ""
    options: list[str] = Field(default=[], description="Suggested answers; free text is always allowed")


class ClassSuggestion(BaseModel):
    name: str
    description: str
    prompts: list[str] = Field(description="Text prompts to try in zero-shot auto-label, best first")
    seen_in_frames: int = Field(description="Number of sampled frames the object was seen in")
    example_frame_ids: list[str] = []
    recommended: bool = Field(description="True when it matches the project goal")


class SuggestionResult(BaseModel):
    engine: Literal["claude", "local", "mock"]
    sampled_frames: int
    classes: list[ClassSuggestion]
    follow_up_questions: list[FollowUpQuestion] = []
    labeling_guide: str = Field(default="", description="Markdown shown next to the labeling canvas")
    created_at: datetime


# --------------------------------------------------------------------------- assets & frames


class Asset(BaseModel):
    id: str
    project_id: str
    filename: str
    kind: Literal["image", "video"]
    size_bytes: int
    width: int | None = None
    height: int | None = None
    duration_s: float | None = None
    frame_count: int = Field(default=0, description="Frames extracted from this asset so far")
    created_at: datetime


class ExtractRequest(BaseModel):
    fps: float = Field(default=1.0, gt=0, le=30, description="Frames sampled per second of video")
    dedupe: bool = Field(
        default=False,
        description="Drop frames that look like the last kept one. "
        "Off by default: with a fixed camera this also drops frames with small objects, such as people",
    )
    dedupe_threshold: int = Field(
        default=6, ge=0, le=32, description="Max perceptual-hash distance (64-bit) to call two frames duplicates"
    )
    max_frames_per_asset: int = Field(default=2000, ge=1)


class FrameStatus(StrEnum):
    """unlabeled -> labeled (by hand) | auto (by an engine) -> reviewed | rejected."""

    unlabeled = "unlabeled"
    labeled = "labeled"
    auto = "auto"
    reviewed = "reviewed"
    rejected = "rejected"


class Frame(BaseModel):
    id: str
    project_id: str
    asset_id: str
    index: int = Field(description="Order inside the project")
    timestamp_s: float | None = Field(description="Position in the source video; null for images")
    width: int
    height: int
    status: FrameStatus
    is_seed: bool
    box_count: int
    min_score: float | None = Field(description="Lowest score among auto boxes; null when there are none")
    revision: int = Field(description="Increases on every annotation change; send it back on save")


class FrameUpdate(BaseModel):
    is_seed: bool | None = None


class SeedSelectRequest(BaseModel):
    count: int = Field(default=15, ge=1, le=100)


# --------------------------------------------------------------------------- classes & annotations


class ClassCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = ""
    prompts: list[str] = []
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class ClassUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = None
    prompts: list[str] | None = None
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


class LabelClass(BaseModel):
    id: str
    project_id: str
    name: str
    description: str
    prompts: list[str]
    color: str
    box_count: int = 0


BBox = Annotated[list[float], Field(min_length=4, max_length=4, description="[x, y, w, h] pixels")]


class AnnotationSource(StrEnum):
    manual = "manual"
    auto = "auto"
    corrected = "corrected"  # an auto box a person moved or re-classed


class AnnotationIn(BaseModel):
    id: str | None = Field(default=None, description="Keep the id of an existing box; omit for a new one")
    class_id: str
    bbox: BBox

    @model_validator(mode="after")
    def _positive_size(self) -> AnnotationIn:
        if self.bbox[2] <= 0 or self.bbox[3] <= 0:
            raise ValueError("bbox width and height must be positive")
        return self


class Annotation(BaseModel):
    id: str
    class_id: str
    bbox: BBox
    source: AnnotationSource
    score: float | None = Field(description="Engine confidence; null for manual boxes")


class AnnotationSet(BaseModel):
    frame_id: str
    revision: int
    status: FrameStatus
    items: list[Annotation]


class AnnotationSave(BaseModel):
    """Replaces every box of the frame. An empty list is valid: a background frame."""

    revision: int = Field(description="Frame.revision last seen; a mismatch returns 409 conflict")
    items: list[AnnotationIn]


# --------------------------------------------------------------------------- jobs


class JobKind(StrEnum):
    extract = "extract"
    suggest = "suggest"
    calibrate = "calibrate"
    autolabel = "autolabel"
    train = "train"
    predict = "predict"


class JobStatus(StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    canceled = "canceled"


class Job(BaseModel):
    id: str
    project_id: str
    kind: JobKind
    status: JobStatus
    progress: Score
    message: str
    error: str | None = None
    result_id: str | None = Field(
        default=None, description="Id of what the job produces: calibration, run or prediction"
    )
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class EpochMetric(BaseModel):
    epoch: int
    epochs: int
    train_loss: float | None = None
    val_loss: float | None = None
    map50: float | None = None
    map50_95: float | None = None
    lr: float | None = None


class JobEvent(BaseModel):
    seq: int
    type: Literal["progress", "metric", "end"]
    at: datetime
    status: JobStatus
    progress: Score
    message: str = ""
    metric: EpochMetric | None = None


# --------------------------------------------------------------------------- auto-label & review


class CalibrateRequest(BaseModel):
    class_ids: list[str] | None = Field(default=None, description="null = every class")


class ClassCalibration(BaseModel):
    class_id: str
    prompt: str = Field(description="Best prompt found against the seed labels")
    threshold: Score
    precision: float | None
    recall: float | None
    f1: float | None = Field(description="null when the seeds contain no box of this class")
    seed_boxes: int
    verdict: Literal["good", "weak", "poor", "no_examples"]


class Calibration(BaseModel):
    """How well zero-shot labeling agrees with the user's seeds.

    Prompt and threshold are tuned on the same seeds, so the numbers are optimistic.
    """

    id: str
    project_id: str
    engine: str
    seed_frames: int
    classes: list[ClassCalibration]
    recommendation: Literal["zero_shot", "active_loop"]
    created_at: datetime


class AutoLabelEngine(StrEnum):
    zero_shot = "zero_shot"  # mechanism A: text prompts, tuned by a calibration
    active_loop = "active_loop"  # mechanism C: quick-train on labeled frames, then predict


class AutoLabelRequest(BaseModel):
    engine: AutoLabelEngine = AutoLabelEngine.zero_shot
    calibration_id: str | None = Field(default=None, description="Required for zero_shot")
    thresholds: dict[str, Score] = Field(default={}, description="class_id -> override of the calibrated value")
    relabel_auto: bool = Field(default=False, description="Also redo frames with status auto; never touches human work")


class ReviewRequest(BaseModel):
    action: Literal["accept", "reject", "reopen"]


class BulkAcceptRequest(BaseModel):
    min_score: Score = Field(description="Accept auto frames whose lowest box score is at least this")


class BulkAcceptResult(BaseModel):
    accepted: int
    remaining: int


# --------------------------------------------------------------------------- training


class ModelOption(BaseModel):
    id: str
    family: Literal["yolo", "rfdetr", "fasterrcnn"]
    label: str
    size: Literal["nano", "small", "medium", "large"]
    license: str
    note: str = ""


class SplitConfig(BaseModel):
    train: float = Field(default=0.7, gt=0, lt=1)
    val: float = Field(default=0.2, gt=0, lt=1)
    test: float = Field(default=0.1, ge=0, lt=1)
    strategy: Literal["by_segment", "random"] = Field(
        default="by_segment",
        description="by_segment keeps neighbouring video frames in one split, so scores are not inflated",
    )
    segment_seconds: int = Field(default=30, ge=1)

    @model_validator(mode="after")
    def _sums_to_one(self) -> SplitConfig:
        if abs(self.train + self.val + self.test - 1) > 1e-6:
            raise ValueError("train + val + test must equal 1")
        return self


class TrainConfig(BaseModel):
    """Every field has a default. null = let the engine choose."""

    model_id: str
    epochs: int = Field(default=100, ge=1, le=2000)
    patience: int = Field(default=20, ge=0, description="Early stopping; 0 disables it")
    batch: int | None = Field(default=None, ge=1, description="null = fit to VRAM")
    imgsz: int | None = Field(default=None, ge=128, le=2048, description="null = model default")
    learning_rate: float | None = Field(default=None, gt=0)
    augment: bool = True
    workers: int = Field(default=4, ge=0, le=16, description="Each worker is a full process on Windows")
    seed: int = 42
    split: SplitConfig = SplitConfig()
    class_ids: list[str] | None = Field(default=None, description="null = every class")
    include_auto_above: Score | None = Field(
        default=None, description="Also train on unreviewed auto frames with min_score at least this"
    )


class TrainingOptions(BaseModel):
    models: list[ModelOption]
    recommended_model_id: str
    reason: str
    defaults: TrainConfig
    trainable_frames: int
    warnings: list[str] = []


class RunCreate(BaseModel):
    name: str | None = None
    config: TrainConfig


class ModelRun(BaseModel):
    id: str
    project_id: str
    name: str
    job_id: str
    status: JobStatus
    config: TrainConfig
    split_counts: dict[Literal["train", "val", "test"], int]
    map50: float | None = None
    map50_95: float | None = None
    created_at: datetime
    finished_at: datetime | None = None


class ClassMetric(BaseModel):
    class_id: str
    name: str
    precision: float
    recall: float
    ap50: float
    ap50_95: float
    support: int
    pr_curve: list[tuple[float, float]] = Field(description="(recall, precision) points, recall ascending")


class ConfusionMatrix(BaseModel):
    labels: list[str] = Field(description="Class names, then 'background' last")
    matrix: list[list[int]] = Field(description="matrix[true][predicted]")


class Artifact(BaseModel):
    name: str
    kind: Literal["weights", "onnx", "log"]
    size_bytes: int
    url: str


class RunReport(BaseModel):
    run_id: str
    evaluated_on: Literal["test", "val"]
    best_epoch: int
    map50: float
    map50_95: float
    precision: float
    recall: float
    per_class: list[ClassMetric]
    confusion: ConfusionMatrix
    artifacts: list[Artifact]
    preview_frame_ids: list[str]


class PredictedBox(BaseModel):
    class_id: str
    bbox: BBox
    score: float


class FramePrediction(BaseModel):
    frame_id: str
    predicted: list[PredictedBox]
    truth: list[Annotation]


class Prediction(BaseModel):
    """Result of trying a trained model on a new image or video."""

    id: str
    run_id: str
    job_id: str
    filename: str
    kind: Literal["image", "video"]
    status: JobStatus
    media_url: str | None = Field(description="Media with boxes drawn; null until the job succeeds")
    created_at: datetime
