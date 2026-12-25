"""The real service on a temporary data folder. Numbers in brackets refer to
docs/reviews/2026-12-24-backend-review-by-codex.md."""

from __future__ import annotations

import io
import json
import os
import zipfile

import cv2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, insert, update
from support import (
    PERSON,
    add_images,
    back_to_version_1,
    drain,
    frames,
    jpeg,
    person_at,
    save,
    write_fixed_camera,
    write_video,
)

from alt import engine_registry, media, tasks
from alt import jobs as q
from alt import schemas as s
from alt.app import create_app
from alt.db import AnnotationRow, AssetRow, FrameRow, JobRow, TrashRow, new_id
from alt.engines import AutoLabeler, Detection, ImageDetections
from alt.job_runner import run
from alt.mock_service import MockService
from alt.real_service import RealService
from alt.service import Conflict, Invalid, NotFound
from alt.storage import empty_trash

BOX = [10.0, 10.0, 50.0, 60.0]


@pytest.fixture
def client(service):
    with TestClient(create_app(service), base_url="http://localhost") as client:
        yield client


class Labeler(AutoLabeler):
    """Finds one fixed box per prompt."""

    name = "fake"
    box = (20.0, 20.0, 40.0, 40.0)
    score = 0.9

    def detect(self, images, prompts, min_score, ctx):
        for image in images:
            yield ImageDetections(image.id, [Detection(c, self.box, self.score) for c in prompts])


@pytest.fixture
def labeler(monkeypatch):
    fake = Labeler()
    monkeypatch.setattr(engine_registry, "auto_labeler", lambda: fake)
    return fake


def class_id(service, project, name="person"):
    return service.create_class(project, s.ClassCreate(name=name)).id


def files(service):
    return sorted(p for p in (service.storage.root / "projects").rglob("*") if p.is_file())


def autolabel(service, project, **options):
    body = s.AutoLabelRequest(**({"engine": "active_loop", "relabel_auto": True} | options))
    service.start_autolabel(project, body)
    [job] = drain(service)
    assert job.status == "succeeded", job


# --------------------------------------------------------------------------- upload, extract, persistence


def test_upload_extract_and_restart(service, project, tmp_path):
    video = write_video(tmp_path / "in.mp4", scenes=[1, 2, 3])
    with video.open("rb") as content:
        asset = service.add_asset(project, "C:\\rekaman\\Kamera 1.MP4", content)
    assert (asset.filename, asset.kind, asset.width, asset.height) == ("Kamera 1.MP4", "video", 320, 240)
    assert asset.size_bytes == video.stat().st_size
    photo = service.add_asset(project, "foto.jpg", io.BytesIO(jpeg(9)))
    service.start_extract(project, s.ExtractRequest(fps=2, dedupe=True))
    [job] = drain(service)
    assert job.message == "4 frames from 2 files, 3 near-duplicates dropped."

    service.close()
    again = RealService(service.storage.root, run_worker=False)
    try:
        assert again.get_project(project).counts.frames == 4
        assert [a.frame_count for a in again.list_assets(project)] == [3, 1]
        found = frames(again, project)
        assert [f.index for f in found] == [0, 1, 2, 3]
        assert [f.timestamp_s for f in found[:3]] == pytest.approx([0, 1, 2], abs=0.01)
        assert found[3].asset_id == photo.id and found[3].timestamp_s is None
        for f in found:
            assert again.frame_image(f.id, "full").is_file() and again.frame_image(f.id, "thumb").is_file()
        assert again.get_job(job.id) == job
    finally:
        again.close()


def test_default_settings_keep_small_moving_objects_of_a_fixed_camera(client, service, project, tmp_path):
    """The owner's decision of 25 Dec 2026: the near-duplicate filter is off unless somebody asks for it."""
    video = write_fixed_camera(tmp_path / "cctv.mp4", seconds=8)
    for settings in ({}, {"dedupe": True}):
        with video.open("rb") as content:
            service.add_asset(project, "cctv.mp4", content)
        assert client.post(f"/api/projects/{project}/extract", json=settings).status_code == 202
        [job] = drain(service)
        assert job.status == "succeeded" and ("dropped" in job.message) == bool(settings)
    kept, filtered = ([f for f in frames(service, project) if f.asset_id == a.id] for a in service.list_assets(project))
    assert [f.timestamp_s for f in kept] == pytest.approx(range(8), abs=0.01)
    assert len(filtered) < len(kept)  # the reason for the default

    views = [cv2.imread(str(service.frame_image(f.id, "full"))).astype(int) for f in kept]
    for second in range(1, 8):  # and the person can be seen in each of them
        (x, y), (w, h) = person_at(second), PERSON
        assert abs(views[second] - views[0])[y : y + h, x : x + w].mean() > 20


def test_the_mock_keeps_all_frames_by_default_too():
    mock = MockService(speed=0, demo=False)
    try:
        with TestClient(create_app(mock), base_url="http://localhost") as client:
            project = mock.create_project(s.ProjectCreate(name="p")).id
            asset = mock.add_asset(project, "cctv.mp4", io.BytesIO(b"any"))
            job = client.post(f"/api/projects/{project}/extract", json={}).json()
            client.get(f"/api/jobs/{job['id']}/stream")  # until it ends
            assert mock.get_job(job["id"]).status == "succeeded"
            assert len(frames(mock, project)) == int(asset.duration_s)
    finally:
        mock.close()


@pytest.mark.parametrize("name", ["a.mp4", "a.jpg", "a.txt"])
def test_unusable_upload_is_refused_and_leaves_nothing(service, project, name):
    with pytest.raises(Invalid):
        service.add_asset(project, name, io.BytesIO(b"nonsense"))
    assert service.list_assets(project) == [] and files(service) == []


def test_a_data_folder_has_one_server(service):
    with pytest.raises(RuntimeError, match="already running"):
        RealService(service.storage.root, run_worker=False)


def test_full_disk_is_a_clear_message(service, project, monkeypatch):
    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("alt.real_service.shutil.copyfileobj", full)
    with pytest.raises(Conflict, match="disk is full"):
        service.add_asset(project, "a.jpg", io.BytesIO(jpeg()))
    assert files(service) == []


# --------------------------------------------------------------------------- [1] [2] human work


def test_1_reopened_human_work_survives_a_relabel(service, project, labeler):
    label = class_id(service, project)
    first, moved, emptied, machine = add_images(service, project, 4)
    save(service, first, label, BOX)
    autolabel(service, project)
    mine = {moved.id: save(service, moved, label, BOX), emptied.id: save(service, emptied, label)}
    for frame in (moved, emptied):
        service.review_frame(frame.id, s.ReviewRequest(action="reopen"))
    before = service.get_annotations(machine.id)
    autolabel(service, project)
    for frame_id, saved in mine.items():
        assert service.get_annotations(frame_id).items == saved.items
    assert service.get_annotations(machine.id).items != before.items


def test_1_a_save_during_the_run_wins(service, project, labeler, monkeypatch):
    label = class_id(service, project)
    first, target = add_images(service, project, 2)
    save(service, first, label, BOX)

    def detect(images, prompts, min_score, ctx):
        for image in images:
            save(service, target, label, BOX)  # the person is faster than the machine
            yield ImageDetections(image.id, [Detection(label, labeler.box, 0.9)])

    monkeypatch.setattr(labeler, "detect", detect)
    autolabel(service, project)
    [box] = service.get_annotations(target.id).items
    assert (box.source, box.bbox) == ("manual", BOX)


def test_2_calibration_of_another_project_is_refused(service, project, labeler):
    label = class_id(service, project)
    [frame, _] = add_images(service, project, 2)
    service.update_frame(frame.id, s.FrameUpdate(is_seed=True))
    save(service, frame, label, BOX)
    service.start_calibrate(project, s.CalibrateRequest())
    [job] = drain(service)
    other = service.create_project(s.ProjectCreate(name="Other")).id
    class_id(service, other)
    add_images(service, other, 1)
    with pytest.raises(NotFound):
        service.start_autolabel(other, s.AutoLabelRequest(calibration_id=job.result_id))
    with pytest.raises(Invalid):
        service.start_calibrate(other, s.CalibrateRequest(class_ids=[label]))


# --------------------------------------------------------------------------- [3] advice


def test_3_another_advisor_than_the_user_saw_is_refused(service, project, monkeypatch):
    add_images(service, project, 1)
    job = service.start_suggest(project)
    with service.db.write() as session:
        row = session.get(JobRow, job.id)
        row.params = {**row.params, "advisor": "claude"}
    [job] = drain(service)
    assert job.status == "failed" and "not available" in job.error
    with pytest.raises(NotFound):
        service.get_suggestions(project)


# --------------------------------------------------------------------------- [4] review


def test_4_every_decision_raises_the_revision_and_blocks_an_old_screen(service, project, labeler):
    label = class_id(service, project)
    first, a, b = add_images(service, project, 3)
    save(service, first, label, BOX)
    autolabel(service, project)
    old = service.get_annotations(a.id)
    assert service.review_frame(a.id, s.ReviewRequest(action="reject")).revision == old.revision + 1
    with pytest.raises(Conflict):
        service.save_annotations(a.id, s.AnnotationSave(revision=old.revision, items=[]))
    old = service.get_annotations(b.id)
    assert service.bulk_accept(project, s.BulkAcceptRequest(min_score=0.5)).accepted == 1
    assert service.get_frame(b.id).revision == old.revision + 1


@pytest.mark.parametrize(
    ("status", "action", "result"),
    [
        ("unlabeled", "accept", None),
        ("labeled", "reopen", None),
        ("auto", "accept", "reviewed"),
        ("auto", "reject", "rejected"),
        ("auto", "reopen", None),
        ("reviewed", "reopen", "auto"),
        ("reviewed", "reject", None),
        ("reviewed", "accept", None),
        ("rejected", "accept", "reviewed"),
        ("rejected", "reopen", "auto"),
        ("rejected", "reject", None),
    ],
)
def test_4_only_the_documented_transitions(service, project, status, action, result):
    [frame] = add_images(service, project, 1)
    with service.db.write() as session:
        session.get(FrameRow, frame.id).status = status
    if result is None:
        with pytest.raises(Conflict):
            service.review_frame(frame.id, s.ReviewRequest(action=action))
        assert service.get_frame(frame.id).revision == frame.revision
    else:
        assert service.review_frame(frame.id, s.ReviewRequest(action=action)).status == result


# --------------------------------------------------------------------------- [5] deletion


def trained(service, project):
    """A project with something of every kind in it."""
    label = class_id(service, project)
    for i, frame in enumerate(add_images(service, project, 10)):
        save(service, frame, label, [10.0 + i, 10, 50, 60])
    run = service.create_run(project, s.RunCreate(config=s.TrainConfig(model_id="rfdetr-nano", epochs=2)))
    drain(service)
    prediction = service.start_prediction(run.id, "new.jpg", io.BytesIO(jpeg(50)))
    drain(service)
    service.export_dataset(project, "coco")
    return run, prediction


def test_5_deleting_a_project_makes_all_of_its_media_unreachable(client, service, project):
    run, prediction = trained(service, project)
    [frame, *_] = frames(service, project)
    urls = [
        f"/api/frames/{frame.id}/image",
        f"/api/predictions/{prediction.id}/media",
        f"/api/runs/{run.id}/artifacts/best.onnx",
        f"/api/runs/{run.id}/previews",
        f"/api/jobs/{run.job_id}",
    ]
    assert [client.get(url).status_code for url in urls] == [200] * len(urls)
    assert client.delete(f"/api/projects/{project}").status_code == 204
    assert [client.get(url).status_code for url in urls] == [404] * len(urls)
    assert not (service.storage.root / "projects" / project).exists()


def test_5_deleting_a_file_removes_upload_and_frames_from_disk(client, service, project):
    [first, second] = add_images(service, project, 2)
    before = len(files(service))
    assert client.delete(f"/api/assets/{first.asset_id}").status_code == 204
    assert client.get(f"/api/frames/{first.id}/image").status_code == 404
    assert len(files(service)) == before - 3  # upload, frame, thumbnail
    assert client.get(f"/api/frames/{second.id}/image").status_code == 200


def test_5_a_file_that_is_still_open_is_deleted_later(service, project, monkeypatch):
    """Windows refuses to delete a file somebody reads."""
    [frame] = add_images(service, project, 1)
    with monkeypatch.context() as patch:
        patch.setattr(service.storage, "remove", lambda path: False)
        service.delete_asset(frame.asset_id)
    with pytest.raises(NotFound):
        service.frame_image(frame.id, "full")
    assert files(service)
    with service.db.write() as session:
        session.execute(update(TrashRow).values(after=q.now()))
    assert empty_trash(service.db, service.storage) == 0
    assert files(service) == []


def test_5_the_cleaner_stays_inside_the_data_folder(service):
    for path in ("../outside", "alt.db", "projects", "projects/.."):
        with pytest.raises(ValueError):
            service.storage.remove(path)


def test_5_mock_uploads_are_removed_on_shutdown():
    mock = MockService(speed=0, demo=False)
    mock.add_asset(mock.create_project(s.ProjectCreate(name="p")).id, "a.jpg", io.BytesIO(jpeg()))
    mock.close()
    assert not mock.dir.exists()


# --------------------------------------------------------------------------- [7] extraction


def test_7_the_same_file_is_never_extracted_twice(service, project):
    service.add_asset(project, "a.jpg", io.BytesIO(jpeg(1)))
    service.start_extract(project, s.ExtractRequest())
    with pytest.raises(Conflict, match="already being extracted"):
        service.start_extract(project, s.ExtractRequest())
    service.add_asset(project, "b.jpg", io.BytesIO(jpeg(2)))
    service.start_extract(project, s.ExtractRequest())
    drain(service)
    assert [f.index for f in frames(service, project)] == [0, 1]
    assert [a.frame_count for a in service.list_assets(project)] == [1, 1]
    with pytest.raises(Conflict, match="no new files"):
        service.start_extract(project, s.ExtractRequest())


def add_video(service, project, tmp_path, scenes, name="cam.mp4"):
    with write_video(tmp_path / name, scenes).open("rb") as content:
        return service.add_asset(project, name, content)


def interrupt(monkeypatch, action, after=15):
    """Run `action` in the middle of decoding."""
    original, calls = media.extract_video, []

    def extract(*args, tick, **options):
        def ticking(fraction, kept):
            calls.append(kept)
            if len(calls) == after:
                action()
            tick(fraction, kept)

        return original(*args, tick=ticking, **options)

    monkeypatch.setattr(media, "extract_video", extract)


def test_7_deleting_the_file_during_extraction_leaves_no_orphans(service, project, tmp_path, monkeypatch):
    asset = add_video(service, project, tmp_path, [1, 2, 3])
    other = service.add_asset(project, "b.jpg", io.BytesIO(jpeg(9)))
    service.start_extract(project, s.ExtractRequest(fps=5))
    interrupt(monkeypatch, lambda: service.delete_asset(asset.id))
    [job] = drain(service)
    assert job.status == "succeeded"
    assert {f.asset_id for f in frames(service, project)} == {other.id}
    empty_trash(service.db, service.storage)
    assert len(files(service)) == 3  # everything of the other file, nothing of the deleted one


def test_7_canceling_halfway_publishes_nothing_and_can_be_retried(service, project, tmp_path, monkeypatch):
    add_video(service, project, tmp_path, [1, 2, 3])
    job = service.start_extract(project, s.ExtractRequest(fps=5, dedupe=False))
    monkeypatch.setattr(q, "CANCEL_CHECK_SECONDS", 0)
    interrupt(monkeypatch, lambda: service.cancel_job(job.id))
    [job] = drain(service)
    assert job.status == "canceled" and frames(service, project) == []
    empty_trash(service.db, service.storage)
    assert len(files(service)) == 1  # the upload

    monkeypatch.undo()
    service.start_extract(project, s.ExtractRequest(fps=1))
    drain(service)
    assert [f.index for f in frames(service, project)] == [0, 1, 2]


def test_7_a_cancel_just_before_publishing_publishes_nothing(service, project, monkeypatch):
    """Too late for the engine's own check, which looks at most every 250 ms."""
    service.add_asset(project, "a.jpg", io.BytesIO(jpeg()))
    job = service.start_extract(project, s.ExtractRequest())
    original = media.extract_image

    def extract(*args):
        result = original(*args)
        service.cancel_job(job.id)
        return result

    monkeypatch.setattr(media, "extract_image", extract)
    [job] = drain(service)
    assert job.status == "canceled" and frames(service, project) == []
    assert len(files(service)) == 1  # the upload
    monkeypatch.undo()
    service.start_extract(project, s.ExtractRequest())  # and the file can be extracted again
    drain(service)
    assert len(frames(service, project)) == 1


def test_7_a_cancel_just_before_boxes_are_written_writes_none(service, project, labeler, monkeypatch):
    label = class_id(service, project)
    first, *_ = add_images(service, project, 3)
    save(service, first, label, BOX)
    job = service.start_autolabel(project, s.AutoLabelRequest(engine="active_loop"))
    original = labeler.detect

    def detect(images, prompts, min_score, ctx):
        for number, result in enumerate(original(images, prompts, min_score, ctx)):
            ctx.check()
            if number == 1:
                service.cancel_job(job.id)
            yield result

    monkeypatch.setattr(labeler, "detect", detect)
    [job] = drain(service)
    assert job.status == "canceled"
    assert [f.status for f in frames(service, project)] == ["labeled", "auto", "unlabeled"]


def test_7_interrupted_attempt_starts_over_without_duplicates(service, project, tmp_path, monkeypatch):
    service.add_asset(project, "b.jpg", io.BytesIO(jpeg(9)))
    add_video(service, project, tmp_path, [1, 1, 2])
    job = service.start_extract(project, s.ExtractRequest(fps=2, dedupe=True))

    def die():
        raise KeyboardInterrupt  # not caught by the runner, like a killed process

    interrupt(monkeypatch, die)
    with pytest.raises(KeyboardInterrupt):
        drain(service)
    assert service.get_project(project).counts.frames == 1  # the image was already complete
    monkeypatch.undo()
    with service.db.write() as session:
        assert q.recover(session) == 1
    [job] = drain(service)
    assert job.status == "succeeded"
    # Also across the interruption the still scene 1 counts once.
    assert [f.index for f in frames(service, project)] == [0, 1, 2]
    empty_trash(service.db, service.storage)
    assert len(files(service)) == 2 + 3 * 2


def test_7_one_bad_file_does_not_stop_the_others(service, project, tmp_path):
    bad = add_video(service, project, tmp_path, [1], "bad.mp4")
    service.add_asset(project, "good.jpg", io.BytesIO(jpeg(9)))
    with service.db.read() as session:
        path = service.storage.path(session.get(AssetRow, bad.id).path)
    path.write_bytes(b"damaged")
    service.start_extract(project, s.ExtractRequest())
    [job] = drain(service)
    assert job.status == "succeeded" and "bad.mp4: not a readable video" in job.message
    service.start_extract(project, s.ExtractRequest())  # only the bad file is left, and may be tried again
    [job] = drain(service)
    assert job.status == "failed" and "bad.mp4" in job.error


# --------------------------------------------------------------------------- [8] classes


def test_8_deleting_a_class_updates_revision_and_score(service, project, labeler):
    keep, drop = class_id(service, project, "person"), class_id(service, project, "helmet")
    [frame, only_dropped, untouched] = add_images(service, project, 3)
    with service.db.write() as session:
        for f, cls, score in (
            (frame, keep, 0.8),
            (frame, drop, 0.3),
            (only_dropped, drop, 0.9),
            (untouched, keep, 0.7),
        ):
            session.add(
                AnnotationRow(frame_id=f.id, class_id=cls, x=1, y=1, w=9, h=9, source="auto", score=score, engine="x")
            )
        session.execute(update(FrameRow).values(status="auto", min_score=0.3, revision=5))
    old = service.get_annotations(frame.id)
    service.delete_class(drop)
    now = {f.id: f for f in frames(service, project)}
    assert (now[frame.id].revision, now[frame.id].min_score, now[frame.id].box_count) == (6, 0.8, 1)
    assert (now[only_dropped.id].revision, now[only_dropped.id].min_score) == (6, None)
    assert now[untouched.id].revision == 5
    items = [s.AnnotationIn(id=b.id, class_id=b.class_id, bbox=b.bbox) for b in old.items]
    with pytest.raises(Conflict):
        service.save_annotations(frame.id, s.AnnotationSave(revision=old.revision, items=items))
    # A frame that lost all of its boxes has no score, so bulk accept leaves it to a person.
    service.bulk_accept(project, s.BulkAcceptRequest(min_score=0))
    assert service.get_frame(only_dropped.id).status == "auto"


# --------------------------------------------------------------------------- [9] [10] training


def test_9_a_report_does_not_change_with_the_project(service, project):
    run, _ = trained(service, project)
    before = service.run_report(run.id), service.run_previews(run.id)
    [label] = service.list_classes(project)
    service.update_class(label.id, s.ClassUpdate(name="renamed"))
    victim = service.get_frame(before[1][0].frame_id)
    snapshot = service.storage.root / "projects" / project / "snapshots" / run.id
    service.delete_asset(victim.asset_id)
    service.delete_class(label.id)
    assert (service.run_report(run.id), service.run_previews(run.id)) == before
    assert before[0].per_class[0].name == "person" and before[1][0].truth
    assert (snapshot / "images" / f"{victim.id}.jpg").is_file()


def test_9_snapshot_follows_the_documented_format(service, project):
    run, _ = trained(service, project)
    snapshot = service.storage.root / "projects" / project / "snapshots" / run.id
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["splits"] == run.split_counts == {"train": 7, "val": 2, "test": 1}
    assert [c["index"] for c in manifest["classes"]] == [0]
    seen = []
    for name in ("train", "val", "test"):
        data = json.loads((snapshot / f"{name}.json").read_text(encoding="utf-8"))
        seen += [i["frame_id"] for i in data["images"]]
        assert all((snapshot / "images" / i["file_name"]).is_file() for i in data["images"])
        assert all(a["area"] == a["bbox"][2] * a["bbox"][3] and a["category_id"] == 0 for a in data["annotations"])
    assert len(seen) == len(set(seen)) == 10


def labeled_frames(service, project, label, moments):
    """Frames of one video at the given seconds, without decoding anything."""
    asset = service.add_asset(project, "a.jpg", io.BytesIO(jpeg()))
    with service.db.write() as session:
        path = session.get(AssetRow, asset.id).path
        for i, t in enumerate(moments):
            row = FrameRow(
                project_id=project, asset_id=asset.id, index=i, timestamp_s=t, path=path, width=320, height=240,
                status="labeled",
            )  # fmt: skip
            session.add(row)
            session.flush()
            session.add(AnnotationRow(frame_id=row.id, class_id=label, x=1, y=1, w=9, h=9, source="manual"))


def config(**options):
    return s.RunCreate(config=s.TrainConfig(model_id="rfdetr-nano", epochs=1, **options))


def test_10_impossible_splits_are_refused_before_queuing(service, project):
    label = class_id(service, project)
    labeled_frames(service, project, label, range(50))  # two segments of 30 s
    with pytest.raises(Conflict, match="only 2"):
        service.create_run(project, config())
    assert service.list_jobs(project) == []
    run = service.create_run(project, config(split=s.SplitConfig(segment_seconds=5)))
    assert min(run.split_counts.values()) >= 5 and sum(run.split_counts.values()) == 50
    run = service.create_run(project, config(split=s.SplitConfig(train=0.001, val=0.999, test=0)))
    assert min(run.split_counts["train"], run.split_counts["val"]) > 0 and run.split_counts["test"] == 0


def test_10_neighbours_stay_in_one_split(service, project):
    label = class_id(service, project)
    labeled_frames(service, project, label, range(300))
    run = service.create_run(project, config())
    snapshot = service.storage.root / "projects" / project / "snapshots" / run.id
    where = {}
    seconds = {f.id: f.timestamp_s for f in frames(service, project)}
    for name in ("train", "val", "test"):
        for image in json.loads((snapshot / f"{name}.json").read_text(encoding="utf-8"))["images"]:
            where.setdefault(int(seconds[image["frame_id"]] // 30), set()).add(name)
    assert len(where) == 10 and all(len(splits) == 1 for splits in where.values())
    assert run.split_counts == {"train": 210, "val": 60, "test": 30}


def test_10_only_the_selected_classes_are_trained(service, project):
    person, helmet = class_id(service, project), class_id(service, project, "helmet")
    for frame in add_images(service, project, 10):
        save(service, frame, person, BOX)
    run = service.create_run(project, config(class_ids=[person]))
    drain(service)
    assert [c.name for c in service.run_report(run.id).per_class] == ["person"]
    with pytest.raises(Conflict, match="no boxes"):
        service.create_run(project, config(class_ids=[helmet]))
    with pytest.raises(Invalid):
        service.create_run(project, config(class_ids=["someone-else"]))


# --------------------------------------------------------------------------- [12] export


def test_12_exports_are_complete_and_independent(service, project):
    person, helmet = class_id(service, project), class_id(service, project, "helmet")
    a, background, rejected, _ = add_images(service, project, 4)
    save(service, a, helmet, [32, 24, 64, 48])
    save(service, background, person)
    with service.db.write() as session:
        session.get(FrameRow, rejected.id).status = "rejected"
    coco, yolo = service.export_dataset(project, "coco"), service.export_dataset(project, "yolo")
    assert service.export_dataset(project, "coco") != coco  # nobody writes into a file someone else downloads
    with zipfile.ZipFile(coco) as archive:
        assert archive.testzip() is None
        data = json.loads(archive.read("annotations.json"))
        assert [i["file_name"] for i in data["images"]] == ["000000.jpg", "000001.jpg"]
        assert [c["name"] for c in data["categories"]] == ["person", "helmet"]
        [box] = data["annotations"]
        assert (box["bbox"], box["category_id"], box["area"]) == ([32, 24, 64, 48], 1, 64 * 48)
        assert "images/000001.jpg" in archive.namelist()
    with zipfile.ZipFile(yolo) as archive:
        assert archive.read("labels/000000.txt") == b"1 0.200000 0.200000 0.200000 0.200000\n"
        assert archive.read("labels/000001.txt") == b""
        assert '0: "person"' in archive.read("data.yaml").decode()


def test_12_a_failed_export_leaves_no_half_archive(service, project, monkeypatch):
    save(service, add_images(service, project, 1)[0], class_id(service, project), BOX)

    def full(*_, **__):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(zipfile.ZipFile, "write", full)
    with pytest.raises(Conflict, match="disk is full"):
        service.export_dataset(project, "coco")
    assert not [p for p in files(service) if p.suffix == ".zip"]


# --------------------------------------------------------------------------- [14] [15] calibration


def calibrated(service, project, labels, count=3):
    first, *_ = add_images(service, project, count)
    service.update_frame(first.id, s.FrameUpdate(is_seed=True))
    save(service, first, labels[0], [20, 20, 40, 40])
    service.start_calibrate(project, s.CalibrateRequest(class_ids=labels))
    [job] = drain(service)
    assert job.status == "succeeded", job
    return first, job.result_id


def outdate(service, project, seed, label, change):
    if change == "seed":
        save(service, seed, label, BOX)
    elif change == "prompt":
        service.update_class(label, s.ClassUpdate(prompts=["worker"]))
    else:
        service.save_spec(project, s.ProjectSpec(min_object_px=40))


CHANGES = pytest.mark.parametrize("change", ["seed", "prompt", "answers"])


@CHANGES
def test_14_a_calibration_from_before_a_change_is_refused(service, project, labeler, change):
    label = class_id(service, project)
    seed, calibration = calibrated(service, project, [label])
    outdate(service, project, seed, label, change)
    with pytest.raises(Conflict, match="Run calibration again"):
        service.start_autolabel(project, s.AutoLabelRequest(calibration_id=calibration))


@CHANGES
def test_14_a_change_while_the_job_waits_stops_it_before_the_engine(service, project, labeler, monkeypatch, change):
    label = class_id(service, project)
    seed, calibration = calibrated(service, project, [label])
    service.start_autolabel(project, s.AutoLabelRequest(calibration_id=calibration))
    outdate(service, project, seed, label, change)
    monkeypatch.setattr(labeler, "detect", lambda *_: pytest.fail("the engine was started"))
    [job] = drain(service)
    assert job.status == "failed" and "Run calibration again" in job.error
    assert [f.status for f in frames(service, project)] == ["labeled", "unlabeled", "unlabeled"]


@CHANGES
def test_14_a_change_while_the_engine_runs_stops_the_writing(service, project, labeler, monkeypatch, change):
    label = class_id(service, project)
    seed, calibration = calibrated(service, project, [label])
    service.start_autolabel(project, s.AutoLabelRequest(calibration_id=calibration))
    original = labeler.detect

    def detect(images, prompts, min_score, ctx):
        for number, result in enumerate(original(images, prompts, min_score, ctx)):
            if number == 1:
                outdate(service, project, seed, label, change)
            yield result

    monkeypatch.setattr(labeler, "detect", detect)
    [job] = drain(service)
    assert job.status == "failed" and "Run calibration again" in job.error
    # The first frame was written while the calibration still held.
    assert [f.status for f in frames(service, project)] == ["labeled", "auto", "unlabeled"]


@pytest.mark.parametrize("interrupted", [False, True], ids=["queued", "running"])
@pytest.mark.parametrize("engine", ["zero_shot", "active_loop"])
def test_14_a_job_from_before_the_upgrade_needs_a_new_calibration(service, project, labeler, engine, interrupted):
    """Version 1 did not store in the job what its calibration was based on."""
    label = class_id(service, project)
    _, calibration = calibrated(service, project, [label])
    chosen = calibration if engine == "zero_shot" else None
    job = service.start_autolabel(project, s.AutoLabelRequest(engine=engine, calibration_id=chosen))
    with service.db.write() as session:
        row = session.get(JobRow, job.id)
        row.params = {k: v for k, v in row.params.items() if k not in ("basis", "calibration_id")}
        if interrupted:
            assert q.claim(session).id == job.id
        back_to_version_1(session)
    service.close()

    again = RealService(service.storage.root, run_worker=False)
    try:
        again.update_class(label, s.ClassUpdate(prompts=["worker"]))
        with again.db.write() as session:
            assert q.recover(session) == interrupted
        [job] = drain(again)
        found = [f.status for f in frames(again, project)]
        if engine == "zero_shot":
            assert job.status == "failed" and "Run calibration again" in job.error
            assert found == ["labeled", "unlabeled", "unlabeled"]
        else:
            assert job.status == "succeeded" and found == ["labeled", "auto", "auto"]
    finally:
        again.close()


def test_14_relabeling_some_classes_keeps_boxes_of_the_others(service, project, labeler):
    person, helmet = class_id(service, project), class_id(service, project, "helmet")
    seed, calibration = calibrated(service, project, [person])
    target = frames(service, project)[1]
    with service.db.write() as session:
        session.add(
            AnnotationRow(frame_id=target.id, class_id=helmet, x=1, y=1, w=9, h=9, source="auto", score=0.4, engine="x")
        )
        session.execute(update(FrameRow).where(FrameRow.id == target.id).values(status="auto", min_score=0.4))
    autolabel(service, project, engine="zero_shot", calibration_id=calibration)
    assert {b.class_id for b in service.get_annotations(target.id).items} == {person, helmet}
    assert service.get_frame(target.id).min_score == 0.4


# --------------------------------------------------------------------------- [16] boxes


def item(label, box, id_=None):
    return s.AnnotationIn(id=id_, class_id=label, bbox=box)


def test_16_invalid_boxes_change_nothing(service, project):
    label = class_id(service, project)
    frame, other = add_images(service, project, 2)
    [mine] = save(service, frame, label, BOX).items
    [theirs] = save(service, other, label, BOX).items
    before = service.get_annotations(frame.id)
    for items in (
        [item(label, BOX, mine.id), item(label, [1, 1, 5, 5], mine.id)],
        [item(label, BOX, theirs.id)],
        [item(label, [float("nan"), 1, 5, 5])],
        [item(label, [1, 1, float("inf"), 5])],
        [item(label, [300, 10, 50, 50])],
        [item(label, [320, 10, 0.4, 50])],
        [item("unknown", BOX)],
    ):
        with pytest.raises(Invalid):
            service.save_annotations(frame.id, s.AnnotationSave(revision=before.revision, items=items))
    assert service.get_annotations(frame.id) == before
    assert len(service.get_annotations(other.id).items) == 1


def test_16_mock_refuses_a_box_sent_twice():
    mock = MockService(speed=0)
    try:
        project = next(p for p in mock.list_projects() if p.counts.frames)
        frame = next(f for f in frames(mock, project.id) if f.box_count)
        box = mock.get_annotations(frame.id).items[0]
        twice = [item(box.class_id, box.bbox, box.id)] * 2
        with pytest.raises(Invalid):
            mock.save_annotations(frame.id, s.AnnotationSave(revision=frame.revision, items=twice))
    finally:
        mock.close()


def test_16_boxes_are_clipped_to_the_image(service, project):
    label = class_id(service, project)
    [frame] = add_images(service, project, 1)
    [box] = save(service, frame, label, [-0.3, 10, 320.5, 50]).items
    assert box.bbox == pytest.approx([0, 10, 320, 50])


def test_16_keep_my_draft_saves_boxes_that_were_deleted_elsewhere(service, project):
    label = class_id(service, project)
    [frame] = add_images(service, project, 1)
    [box] = save(service, frame, label, BOX).items
    empty = save(service, frame, label)
    body = s.AnnotationSave(revision=empty.revision, items=[item(label, BOX, box.id)])
    [saved] = service.save_annotations(frame.id, body).items
    assert saved.id != box.id and (saved.bbox, saved.source) == (BOX, "manual")


def test_16_engine_boxes_outside_a_small_image_are_dropped(service, project, labeler):
    label = class_id(service, project)
    first, target = add_images(service, project, 2)
    save(service, first, label, BOX)
    labeler.box = (500.0, 100.0, 80.0, 90.0)
    autolabel(service, project)
    assert service.get_annotations(target.id).items == []
    labeler.box = (300.0, 200.0, 80.0, 90.0)
    autolabel(service, project)
    assert service.get_annotations(target.id).items[0].bbox == [300, 200, 20, 40]


# --------------------------------------------------------------------------- [17] event stream


def finished_job(service, project):
    add_images(service, project, 1)
    [job] = service.list_jobs(project)
    return job.id


def test_17_stream_resumed_at_or_after_the_end_closes(client, service, project):
    job = finished_job(service, project)
    last = service.job_events(job, 0)[-1].seq
    for cursor in (last, last + 1000, 10**30):
        text = client.get(f"/api/jobs/{job}/stream", headers={"Last-Event-ID": str(cursor)}).text
        assert text.count("event: ") == 1 and "event: end" in text


def test_17_events_are_ordered_with_one_end(client, service, project):
    job = finished_job(service, project)
    events = client.get(f"/api/jobs/{job}/events").json()
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert [e["type"] for e in events].count("end") == 1 and events[-1]["type"] == "end"
    assert client.get(f"/api/jobs/{job}/events?after_seq=-1").status_code == 422


def test_17_mock_stream_closes_too():
    mock = MockService(speed=0)
    try:
        with TestClient(create_app(mock), base_url="http://localhost") as client:
            job = next(iter(mock.jobs))
            text = client.get(f"/api/jobs/{job}/stream", headers={"Last-Event-ID": "99999"}).text
            assert text.count("event: end") == 1
            assert client.get(f"/api/jobs/{job}/events?after_seq=-1").status_code == 422
    finally:
        mock.close()


def test_17_deleting_the_job_ends_an_open_stream(client, service, project, monkeypatch):
    add_images(service, project, 1)
    job = service.start_suggest(project)  # stays queued, so the stream stays open
    original, calls = service.job_events, []

    def job_events(job_id, after_seq):
        calls.append(after_seq)
        if len(calls) == 2:
            with service.db.write() as session:
                session.execute(delete(JobRow).where(JobRow.id == job_id))
        return original(job_id, after_seq)

    monkeypatch.setattr(service, "job_events", job_events)
    response = client.get(f"/api/jobs/{job.id}/stream")
    assert response.status_code == 200 and response.text.count("event: ") == 1
    assert client.get(f"/api/jobs/{job.id}/stream").status_code == 404


# --------------------------------------------------------------------------- [18] many frames


def test_18_number_of_queries_does_not_grow_with_the_frames(service, project):
    label = class_id(service, project)
    [frame] = add_images(service, project, 1)
    statements = []
    event.listen(service.db.engine, "before_cursor_execute", lambda *args: statements.append(args[2]))

    def cost():
        counts = []
        for call in (
            lambda: frames(service, project),
            lambda: service.get_project(project),
            lambda: service.list_assets(project),
            lambda: service.list_classes(project),
        ):
            statements.clear()
            call()
            counts.append(len(statements))
        return counts

    small = cost()
    ids = [new_id() for _ in range(20_000)]
    with service.db.write() as session:
        session.execute(
            insert(FrameRow),
            [
                {
                    "id": id_,
                    "project_id": project,
                    "asset_id": frame.asset_id,
                    "index": i + 1,
                    "path": "x",
                    "width": 9,
                    "height": 9,
                    "status": "auto",
                    "min_score": i / 20_000,
                }  # fmt: skip
                for i, id_ in enumerate(ids)
            ],
        )
        session.execute(
            insert(AnnotationRow),
            [
                {"id": new_id(), "frame_id": id_, "class_id": label, "x": 1, "y": 1, "w": 1, "h": 1, "source": "auto"}
                for id_ in ids
            ],
        )
    assert cost() == small
    assert service.get_project(project).counts.auto == 20_000
    [lowest] = frames(service, project, sort="score", limit=1)
    assert lowest.min_score == 0
    with service.db.read() as session:
        plan = session.connection().exec_driver_sql(
            "EXPLAIN QUERY PLAN SELECT count(*) FROM frames WHERE project_id='a' AND status='unlabeled' AND is_seed=1"
        )
        assert "COVERING INDEX ix_frames_status" in str(plan.all())


# --------------------------------------------------------------------------- rest of the interface


def test_seeds_are_varied_and_labeled_ones_stay(service, project, tmp_path):
    label = class_id(service, project)
    asset_scenes = [1, 1, 1, 1, 2, 3]
    with write_video(tmp_path / "v.mp4", asset_scenes).open("rb") as content:
        service.add_asset(project, "v.mp4", content)
    service.start_extract(project, s.ExtractRequest(fps=1, dedupe=False))
    drain(service)
    chosen = service.select_seeds(project, s.SeedSelectRequest(count=3))
    assert len({asset_scenes[f.index] for f in chosen}) == 3
    save(service, chosen[0], label, BOX)
    again = service.select_seeds(project, s.SeedSelectRequest(count=3))
    assert len(again) == 3 and chosen[0].id in {f.id for f in again}
    assert len(service.select_seeds(project, s.SeedSelectRequest(count=100))) == 6


def test_unlabeled_seeds_wait_for_a_person(service, project, labeler):
    label = class_id(service, project)
    first, seed, rest = add_images(service, project, 3)
    save(service, first, label, BOX)
    service.update_frame(seed.id, s.FrameUpdate(is_seed=True))
    autolabel(service, project)
    assert (service.get_frame(seed.id).status, service.get_frame(rest.id).status) == ("unlabeled", "auto")


def test_simulated_results_say_so(service, project):
    """In real mode, invented numbers sit next to the user's own data."""
    run, prediction = trained(service, project)
    assert "simulated" in run.name.lower()
    assert "simulated" in service.training_options(project).warnings[0].lower()
    assert "Simulated" in service.get_job(prediction.job_id).message
    assert "not a trained model" in service.run_artifact(run.id, "best.pt").read_text(encoding="utf-8")
    assert len(service.run_metrics(run.id)) == 2


def test_every_job_kind_has_a_task():
    assert set(tasks.TASKS) == set(s.JobKind)


def test_a_stale_attempt_cannot_write(service, project):
    """[6] A process that was given up on may still be alive for a moment."""
    service.add_asset(project, "a.jpg", io.BytesIO(jpeg()))
    job = service.start_extract(project, s.ExtractRequest())
    with service.db.write() as session:
        q.claim(session)
    with service.db.write() as session:
        q.recover(session)
        assert q.claim(session).attempt == 2
    run(service.db, service.storage, job.id, attempt=1)
    assert service.get_job(job.id).status == "running" and frames(service, project) == []
    run(service.db, service.storage, job.id, attempt=2)
    assert service.get_job(job.id).status == "succeeded" and len(frames(service, project)) == 1


def test_a_link_or_a_copy_gives_the_same_snapshot(service, project, monkeypatch):
    """exFAT disks have no hard links."""
    label = class_id(service, project)
    for frame in add_images(service, project, 10):
        save(service, frame, label, BOX)

    def unsupported(*_):
        raise OSError("not supported")

    monkeypatch.setattr(os, "link", unsupported)
    run = service.create_run(project, config())
    assert len(list((service.storage.root / "projects" / project / "snapshots" / run.id / "images").iterdir())) == 10
