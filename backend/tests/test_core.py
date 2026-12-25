from __future__ import annotations

import re
import tomllib
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from alt.calibration import Seed, best_threshold, calibrate, iou
from alt.config import REPO_ROOT, Settings
from alt.db import AnnotationRow, AssetRow, ClassRow, FrameRow, ProjectRow, open_database
from alt.engines import AutoLabeler, Detection, ImageDetections, ImageRef, JobContext
from alt.interview import QUESTIONS
from alt.schemas import ProjectSpec, SplitConfig

BOX = (10.0, 10.0, 20.0, 20.0)
FAR = (200.0, 200.0, 20.0, 20.0)


def test_iou():
    assert iou(BOX, BOX) == 1
    assert iou(BOX, FAR) == 0
    assert iou((0, 0, 10, 10), (5, 0, 10, 10)) == pytest.approx(1 / 3)


def test_best_threshold_drops_low_scoring_false_positives():
    found = [Detection("c", BOX, 0.8), Detection("c", FAR, 0.3), Detection("c", BOX, 0.2)]
    best = best_threshold({"a": [BOX]}, {"a": found})
    assert (best.threshold, best.precision, best.recall, best.f1) == (0.8, 1, 1, 1)


def test_equal_scores_are_counted_together():
    best = best_threshold({"a": [BOX]}, {"a": [Detection("c", BOX, 0.5), Detection("c", FAR, 0.5)]})
    assert best.precision == 0.5


class ByPrompt(AutoLabeler):
    name = "fake"

    def detect(self, images, prompts, min_score, ctx):
        for image in images:
            yield ImageDetections(image.id, [Detection(c, BOX, 0.9) for c, p in prompts.items() if p == "hard hat"])


def test_calibrate_picks_the_prompt_that_matches_the_seeds():
    seed = Seed(ImageRef("a", Path("a.jpg"), 640, 480), [("helmet", BOX), ("person", FAR)])
    prompts = {"helmet": ["helmet", "hard hat"], "person": ["person"], "truck": ["truck"]}
    result = {c.class_id: c for c in calibrate(ByPrompt(), [seed], prompts, JobContext())}
    assert (result["helmet"].prompt, result["helmet"].verdict) == ("hard hat", "good")
    assert (result["person"].f1, result["person"].verdict) == (0, "poor")
    assert (result["truck"].f1, result["truck"].verdict) == (None, "no_examples")


class JointText(AutoLabeler):
    """Reads all prompts as one text, like Grounding DINO: company changes the score."""

    name = "joint"

    def __init__(self):
        self.calls = []

    def detect(self, images, prompts, min_score, ctx):
        self.calls.append(dict(prompts))
        for image in images:
            score = 0.4 if len(prompts) > 1 else 0.9
            yield ImageDetections(image.id, [Detection(c, BOX, score) for c, p in prompts.items() if p != "helmet"])


def test_calibrated_thresholds_hold_when_all_prompts_run_together():
    """Finding 15: the second helmet prompt is tried alone, but auto-label runs it next to `person`."""
    seed = Seed(ImageRef("a", Path("a.jpg"), 640, 480), [("helmet", BOX), ("person", BOX)])
    labeler = JointText()
    prompts = {"helmet": ["helmet", "hard hat"], "person": ["person"]}
    result = {c.class_id: c for c in calibrate(labeler, [seed], prompts, JobContext())}
    assert labeler.calls[-1] == {"helmet": "hard hat", "person": "person"}
    assert (result["helmet"].threshold, result["person"].threshold) == (0.4, 0.4)


def test_calibration_ignores_objects_below_the_size_from_the_interview():
    seed = Seed(ImageRef("a", Path("a.jpg"), 640, 480), [("helmet", BOX)])
    [result] = calibrate(ByPrompt(), [seed], {"helmet": ["hard hat"]}, JobContext(), min_object_px=21)
    assert result.f1 == 0


def test_setup_installs_the_tested_versions():
    """Finding 20. Every dependency is pinned, and these tests ran with the pinned versions."""
    lines = (REPO_ROOT / "backend" / "constraints.txt").read_text(encoding="utf-8").splitlines()
    pinned = dict(line.split("==") for line in lines if line and not line.startswith("#"))
    pinned = {name.lower().replace("_", "-"): version for name, version in pinned.items()}
    project = tomllib.loads((REPO_ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    wanted = project["dependencies"] + project["optional-dependencies"]["dev"]
    names = {re.split(r"[<>=\[ ]", item)[0].lower() for item in wanted}
    assert names <= set(pinned)
    assert {name: version(name) for name in names} == {name: pinned[name] for name in names}
    assert "-c backend/constraints.txt" in (REPO_ROOT / "scripts" / "setup.ps1").read_text(encoding="utf-8")


def test_unknown_mode_is_refused(monkeypatch):
    monkeypatch.setenv("ALT_MODE", "production")
    with pytest.raises(ValueError, match="ALT_MODE"):
        Settings.from_env()


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.20", "training-pc"])
def test_server_refuses_to_listen_beyond_this_computer(monkeypatch, host):
    monkeypatch.setenv("ALT_HOST", host)
    with pytest.raises(ValueError, match="ALT_HOST"):
        Settings.from_env()


def test_server_listens_on_this_computer_by_default(monkeypatch):
    monkeypatch.delenv("ALT_HOST", raising=False)
    assert Settings.from_env().host == "127.0.0.1"
    monkeypatch.setenv("ALT_HOST", "localhost")
    assert Settings.from_env().host == "localhost"


def test_every_question_is_a_spec_field():
    assert {q.id for q in QUESTIONS} == set(ProjectSpec.model_fields) - {"follow_up_answers"}
    for question in QUESTIONS:
        if question.type == "single":
            assert getattr(ProjectSpec(), question.id) in {o.value for o in question.options}


def test_split_must_sum_to_one():
    with pytest.raises(ValueError):
        SplitConfig(train=0.8, val=0.3, test=0.1)


def test_deleting_a_project_deletes_everything_under_it(tmp_path):
    with Session(open_database(tmp_path / "alt.db")) as session:
        project = ProjectRow(name="p")
        session.add(project)
        session.flush()
        asset = AssetRow(project_id=project.id, filename="a.mp4", path="a.mp4", kind="video", size_bytes=1)
        label = ClassRow(project_id=project.id, position=0, name="person", color="#ffffff")
        session.add_all([asset, label])
        session.flush()
        frame = FrameRow(project_id=project.id, asset_id=asset.id, index=0, path="f.jpg", width=1, height=1)
        session.add(frame)
        session.flush()
        session.add(AnnotationRow(frame_id=frame.id, class_id=label.id, x=0, y=0, w=1, h=1, source="manual"))
        session.commit()
        assert session.get(ProjectRow, project.id).created_at.tzinfo == UTC
        assert session.get(ProjectRow, project.id).created_at <= datetime.now(UTC)
        session.delete(project)
        session.commit()
        assert session.scalar(select(func.count()).select_from(AnnotationRow)) == 0
