"""Fixed choices shared by the mock and the real service: file types, colours and training models."""

from __future__ import annotations

from . import schemas as s

COLORS = ["#e4572e", "#2e86ab", "#f2b134", "#5fad56", "#9b5de5", "#00a6a6", "#d81159", "#8f6f4e"]
VIDEO_SUFFIXES = {".mp4", ".avi", ".mov", ".mkv", ".m4v", ".webm"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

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


def recommend_model(spec: s.ProjectSpec) -> tuple[str, str]:
    """(model id, reason) from the interview answers."""
    if spec.deploy_target in (s.DeployTarget.edge, s.DeployTarget.cpu):
        return "rfdetr-nano", "The model will run on an edge device or a CPU, so the smallest one fits."
    if spec.priority == s.Priority.speed:
        return "rfdetr-nano", "Your answers put speed first."
    if spec.priority == s.Priority.accuracy:
        return "rfdetr-medium", "Your answers put accuracy first."
    return "rfdetr-small", "A balance of speed and accuracy."
