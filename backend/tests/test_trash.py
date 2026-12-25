"""Publishing a file against cleaning it up, from docs/reviews/2026-12-25-backend-phase1-outcomes.md."""

from __future__ import annotations

import io
import os
import sqlite3
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from support import add_images, back_to_version_1, drain, frames, jpeg, save

from alt import media, real_service, storage
from alt import schemas as s
from alt.db import SCHEMA_VERSION, AssetRow, Database, ProjectRow, TrashRow, now
from alt.real_service import RealService
from alt.service import Conflict
from alt.storage import JOB, SERVER, abandon, discard, empty_trash, release, reserve

BOX = [10.0, 10.0, 50.0, 60.0]


@pytest.fixture
def clock(monkeypatch):
    """Moves the cleaner's clock forward, as sleeping does to a computer."""
    ahead = timedelta()

    def advance(**step):
        nonlocal ahead
        ahead += timedelta(**step)

    monkeypatch.setattr(storage, "now", lambda: now() + ahead)
    return advance


def trash(service) -> dict[str, TrashRow]:
    with service.db.read() as session:
        return {row.path: row for row in session.scalars(select(TrashRow))}


def after(monkeypatch, owner, name, action):
    """Run `action` once, right after the first call of `owner.name`."""
    original, done = getattr(owner, name), []

    def wrapped(*args, **options):
        result = original(*args, **options)
        if not done:
            done.append(True)
            action()
        return result

    monkeypatch.setattr(owner, name, wrapped)


def labeled(service, project, count=10):
    label = service.create_class(project, s.ClassCreate(name="person")).id
    for frame in add_images(service, project, count):
        save(service, frame, label, BOX)


# --------------------------------------------------------------------------- publishing against cleaning


def upload(service, project):
    asset = service.add_asset(project, "new.jpg", io.BytesIO(jpeg(70)))
    with service.db.read() as session:
        return service.storage.path(session.get(AssetRow, asset.id).path)


def extract(service, project):
    service.add_asset(project, "new.jpg", io.BytesIO(jpeg(70)))
    service.start_extract(project, s.ExtractRequest())
    [job] = drain(service)
    assert job.status == "succeeded", job
    return service.frame_image(frames(service, project)[-1].id, "full")


def train(service, project):
    run = service.create_run(project, s.RunCreate(config=s.TrainConfig(model_id="rfdetr-nano", epochs=1)))
    return service.storage.root / "projects" / project / "snapshots" / run.id / "manifest.json"


def predict(service, project):
    [run] = service.list_runs(project)
    prediction = service.start_prediction(run.id, "new.jpg", io.BytesIO(jpeg(71)))
    drain(service)
    return service.prediction_media(prediction.id)


def export(service, project):
    return service.export_dataset(project, "coco")


@pytest.mark.parametrize(
    ("make", "owner", "step"),
    [
        (upload, media, "probe_image"),
        (extract, media, "extract_image"),
        (train, real_service, "write_snapshot"),
        (predict, media, "probe_image"),
        (export, real_service, "write_export"),
    ],
)
def test_a_slow_writer_keeps_its_file(service, project, monkeypatch, clock, make, owner, step):
    """The computer sleeps for a day while the file is written. The cleaner wakes up first."""
    labeled(service, project)
    if make is predict:
        train(service, project)
        drain(service)

    def wake_up():
        clock(days=1)
        assert empty_trash(service.db, service.storage) == 0

    after(monkeypatch, owner, step, wake_up)
    path = make(service, project)
    assert path.is_file()
    assert empty_trash(service.db, service.storage) == 0
    assert path.is_file()


def test_a_cleaner_that_is_already_busy_leaves_a_finished_upload_alone(service, project, monkeypatch, clock):
    """The reviewer's order: the cleaner reads its list, the upload becomes valid, the cleaner deletes its list."""
    with service.db.write() as session:
        discard(session, "projects/old")
    received, go_on = threading.Event(), threading.Event()

    def wait():
        received.set()
        assert go_on.wait(10)

    after(monkeypatch, media, "probe_image", wait)
    remove, removed = service.storage.remove, []
    with ThreadPoolExecutor(1) as pool:
        uploading = pool.submit(upload, service, project)
        assert received.wait(10)
        clock(days=1)

        def slow_remove(path):
            go_on.set()
            uploading.result(10)  # published while the cleaner works through its list
            removed.append(path)
            return remove(path)

        monkeypatch.setattr(service.storage, "remove", slow_remove)
        empty_trash(service.db, service.storage)
    assert removed == ["projects/old"]
    assert uploading.result().is_file() and trash(service) == {}


def test_a_file_given_to_the_cleaner_is_never_published(service, project, monkeypatch):
    """The other winner of the same race: no row may point at a file that is being deleted."""

    def lose():
        with service.db.write() as session:
            release(session, SERVER)

    after(monkeypatch, media, "probe_image", lose)
    with pytest.raises(Conflict, match="Try again"):
        service.add_asset(project, "a.jpg", io.BytesIO(jpeg()))
    assert service.list_assets(project) == []
    empty_trash(service.db, service.storage)
    assert not [p for p in (service.storage.root / "projects").rglob("*") if p.is_file()]


def test_files_of_a_server_that_died_are_cleaned_up_at_the_next_start(service, project):
    with service.db.write() as session:
        for path, writer in (("projects/x/half.mp4", SERVER), ("projects/x/frames", JOB)):
            reserve(session, path, writer)
    half = service.storage.path("projects/x/half.mp4")
    half.parent.mkdir(parents=True)
    half.write_bytes(b"half")
    service.close()
    again = RealService(service.storage.root, run_worker=False)
    try:
        empty_trash(again.db, again.storage)
        assert not half.exists()
        assert list(trash(again)) == ["projects/x/frames"]  # a job process may still be alive; the worker knows
    finally:
        again.close()


# --------------------------------------------------------------------------- exports


def test_an_export_is_kept_for_an_hour_after_it_was_finished(service, project, monkeypatch, clock):
    labeled(service, project, 1)
    after(monkeypatch, real_service, "write_export", lambda: clock(hours=2))
    path = export(service, project)
    for minutes, there in ((59, True), (2, False)):
        clock(minutes=minutes)
        empty_trash(service.db, service.storage)
        assert path.exists() == there


@pytest.mark.parametrize("windows", [True, False])
def test_an_export_that_is_still_being_read_stays_readable(service, project, monkeypatch, clock, windows):
    labeled(service, project, 3)
    path = export(service, project)
    whole = path.read_bytes()
    with path.open("rb") as reader, monkeypatch.context() as patch:
        if windows:

            def refuse(self, missing_ok=False):
                raise PermissionError(13, "The process cannot access the file because it is being used", str(self))

            patch.setattr(Path, "unlink", refuse)
        start = reader.read(100)
        clock(hours=2)
        stuck = empty_trash(service.db, service.storage)
        if windows:
            assert stuck == 1 and path.exists()
        content = start + reader.read()
    assert content == whole
    assert zipfile.ZipFile(io.BytesIO(content)).testzip() is None
    clock(minutes=1)
    assert empty_trash(service.db, service.storage) == 0
    assert not path.exists() and trash(service) == {}


# --------------------------------------------------------------------------- two cleaners


@pytest.mark.parametrize("locked", [False, True])
def test_a_late_cleaner_does_not_touch_a_newer_order(service, monkeypatch, clock, locked):
    """API and worker delete A together. Before the slow one is done, B is discarded."""
    with service.db.write() as session:
        discard(session, "projects/A")
    clock(minutes=1)
    remove, calls = service.storage.remove, []

    def slow_remove(path):
        calls.append(path)
        if len(calls) == 1:
            clock(minutes=1)  # so slow that its claim ran out
            assert empty_trash(service.db, service.storage) == 0  # the other cleaner does all of it
            with service.db.write() as session:
                discard(session, "projects/B")
            return not locked
        return remove(path)

    monkeypatch.setattr(service.storage, "remove", slow_remove)
    empty_trash(service.db, service.storage)
    before = trash(service)
    assert calls == ["projects/A", "projects/A"] and list(before) == ["projects/B"]
    clock(minutes=1)
    empty_trash(service.db, service.storage)
    assert calls[2:] == ["projects/B"] and trash(service) == {}


def test_a_postponed_delete_belongs_to_whoever_claimed_it_last(service, monkeypatch, clock):
    """The first cleaner finds the file locked and is slow to say so. Meanwhile another one postponed it too."""
    with service.db.write() as session:
        claim = discard(session, "projects/A")
    seen = []

    def locked(path):
        if not seen:
            seen.append(None)
            clock(minutes=1)
            assert empty_trash(service.db, service.storage) == 1
            seen[0] = trash(service)["projects/A"]
            clock(seconds=10)
        return False

    with monkeypatch.context() as patch:
        patch.setattr(service.storage, "remove", locked)
        assert empty_trash(service.db, service.storage, claim) == 1
    row = trash(service)["projects/A"]
    assert (row.claim, row.after) == (seen[0].claim, seen[0].after) and row.claim != claim
    clock(seconds=15)  # 25 of the 30 seconds: not yet
    monkeypatch.setattr(service.storage, "remove", lambda path: pytest.fail("too early"))
    empty_trash(service.db, service.storage)
    monkeypatch.undo()
    assert list(trash(service)) == ["projects/A"]


def test_a_cleaner_that_dies_leaves_its_work_to_the_next(service, monkeypatch, clock):
    folder = service.storage.path("projects/A")
    folder.mkdir(parents=True)
    with service.db.write() as session:
        claim = discard(session, "projects/A")

    def die(path):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(service.storage, "remove", die)
        with pytest.raises(KeyboardInterrupt):
            empty_trash(service.db, service.storage, claim)
    clock(minutes=1)
    empty_trash(service.db, service.storage)
    assert not folder.exists() and trash(service) == {}


def test_deleting_a_folder_somebody_else_deletes_too_removes_all_of_it(service, monkeypatch):
    folder = service.storage.path("projects/A")
    folder.mkdir(parents=True)
    for name in "abc":
        (folder / name).write_bytes(b"x")
    original, calls = storage.shutil.rmtree, []

    def rmtree(path):
        calls.append(path)
        if len(calls) == 1:
            (folder / "a").unlink()
            raise FileNotFoundError(2, "gone", str(folder / "a"))
        original(path)

    monkeypatch.setattr(storage.shutil, "rmtree", rmtree)
    assert service.storage.remove("projects/A") and not folder.exists()


@pytest.mark.parametrize("kind", ["file", "folder"])
@pytest.mark.parametrize("order", ["empty_trash", "abandon"])
def test_a_file_that_cannot_be_checked_is_tried_again(service, monkeypatch, clock, kind, order):
    """Access denied is not the same as gone: `Path.exists` answers False to both."""
    path = target = service.storage.path("projects/A")
    if kind == "folder":
        target.mkdir(parents=True)
        path = target / "000001.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    with service.db.write() as session:
        if order == "abandon":
            reserve(session, "projects/A", SERVER)
        else:
            claim = discard(session, "projects/A")

    def denied(original):
        def check(name, *args, **options):
            if name in (target, str(target)):
                raise PermissionError(13, "Access is denied", str(target))
            return original(name, *args, **options)

        return check

    with monkeypatch.context() as patch:
        patch.setattr(os, "stat", denied(os.stat))
        patch.setattr(os, "lstat", denied(os.lstat))
        if order == "abandon":
            abandon(service.db, service.storage, "projects/A")
        else:
            assert empty_trash(service.db, service.storage, claim) == 1
    assert path.exists() and list(trash(service)) == ["projects/A"]
    clock(minutes=1)
    assert empty_trash(service.db, service.storage) == 0
    assert not target.exists() and trash(service) == {}


# --------------------------------------------------------------------------- the database itself


def full_commit(monkeypatch, service, failing):
    """Let the commits with these numbers fail the way SQLite reports a full disk."""
    dialect, calls = service.db.engine.dialect, []
    original = dialect.do_commit

    def do_commit(connection):
        calls.append(None)
        if len(calls) in failing:
            error = sqlite3.OperationalError("database or disk is full")
            error.sqlite_errorcode = sqlite3.SQLITE_FULL
            raise error
        original(connection)

    monkeypatch.setattr(dialect, "do_commit", do_commit)


@pytest.mark.parametrize("failing", [{2}, {2, 3}], ids=["once", "also-while-cleaning-up"])
@pytest.mark.parametrize("make", [upload, train, export])
def test_a_failed_commit_on_a_full_disk_leaves_no_file_and_no_row(service, project, monkeypatch, make, failing):
    """The first commit reserves the file, the second one would publish it."""
    labeled(service, project)
    before = service.list_assets(project), service.list_runs(project), service.list_jobs(project)
    projects = service.storage.root / "projects"
    files = {p for p in projects.rglob("*") if p.is_file()}
    with monkeypatch.context() as patch:
        full_commit(patch, service, failing)
        with pytest.raises(Conflict, match="disk is full"):
            make(service, project)
    assert (service.list_assets(project), service.list_runs(project), service.list_jobs(project)) == before
    assert {p for p in projects.rglob("*") if p.is_file()} == files
    assert make(service, project).is_file()  # after making room, the same request works


def test_sqlite_out_of_space_is_a_clear_message(service):
    """A real SQLITE_FULL: the database may not grow."""
    with pytest.raises(Conflict, match="disk is full"), service.db.write() as session:
        session.connection().exec_driver_sql("PRAGMA max_page_count = 1")
        session.add(ProjectRow(name="big", description="x" * 2_000_000))
    assert service.list_projects() == []


def test_a_database_of_the_previous_version_is_upgraded(tmp_path):
    path = tmp_path / "alt.db"
    old = Database(path)
    with old.write() as session:
        session.add(ProjectRow(id="p", name="kept"))
        back_to_version_1(session)
        run = session.connection().exec_driver_sql
        run("INSERT INTO trash (path, after) VALUES ('projects/a', '2026-12-24 10:00:00.000000')")
        run("INSERT INTO trash (path, after) VALUES ('projects/b', '2026-12-24 11:00:00.000000')")
    old.close()
    for _ in range(2):  # the second time there is nothing left to upgrade
        db = Database(path)
        with db.read() as session:
            rows = session.scalars(select(TrashRow).order_by(TrashRow.after)).all()
            assert [(row.path, row.after.hour, row.writer) for row in rows] == [
                ("projects/a", 10, None),
                ("projects/b", 11, None),
            ]
            assert len({row.id for row in rows}) == 2 and session.get(ProjectRow, "p").name == "kept"
            assert session.connection().exec_driver_sql("PRAGMA user_version").scalar_one() == SCHEMA_VERSION
        db.close()
