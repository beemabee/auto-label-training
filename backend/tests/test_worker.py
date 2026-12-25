"""Queue and worker with real processes and real locks. Findings [6] and [19]."""

from __future__ import annotations

import ctypes
import io
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psutil
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from support import add_images, frames, jpeg, save, wait_for, wait_job, write_video

from alt import jobs as q
from alt import schemas as s
from alt import windows_job, worker
from alt.app import create_app
from alt.config import data_folder
from alt.db import Database, JobEventRow, JobRow, ProjectRow, TrashRow
from alt.job_runner import JOB_LOCK
from alt.processes import ProcessTree, descendants, kill_all, start_module
from alt.real_service import RealService
from alt.service import Conflict, NotFound
from alt.storage import JOB, ProcessLock, reserve


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "data gudang é 倉庫"


@pytest.fixture
def quiet(folder):
    """A service without a worker, so the test decides when jobs run."""
    service = RealService(folder, run_worker=False)
    yield service
    service.close()


def long_training(service: RealService) -> tuple[str, s.ModelRun]:
    """A job that would take minutes and stops at once when asked."""
    project = service.create_project(s.ProjectCreate(name="p")).id
    label = service.create_class(project, s.ClassCreate(name="person")).id
    for frame in add_images(service, project, 10):
        save(service, frame, label, [1, 1, 50, 50])
    config = s.TrainConfig(model_id="rfdetr-nano", epochs=2000)
    return project, service.create_run(project, s.RunCreate(config=config))


def running(service: RealService, job_id: str) -> bool:
    return service.get_job(job_id).progress > 0


def ends(service: RealService, job_id: str) -> int:
    return [e.type for e in service.job_events(job_id, 0)].count("end")


def job_processes(folder) -> list[psutil.Process]:
    found = []
    for process in psutil.process_iter():
        try:
            line = process.cmdline()
        except psutil.Error:
            continue
        if "alt.job_runner" in line and str(folder) in line:
            found.append(process)
    return found


def test_upload_to_frames_through_the_real_worker(folder, tmp_path):
    service = RealService(folder)
    try:
        with TestClient(create_app(service), base_url="http://localhost") as client:
            project = client.post("/api/projects", json={"name": "p"}).json()["id"]
            video = write_video(tmp_path / "cam.mp4", scenes=[1, 2, 3])
            with video.open("rb") as content:
                url = f"/api/projects/{project}/assets"
                assert client.post(url, files={"file": ("rekaman é.mp4", content)}).status_code == 201
            job = client.post(f"/api/projects/{project}/extract", json={"fps": 2}).json()
            text = client.get(f"/api/jobs/{job['id']}/stream").text  # follows live until the job ends
            assert text.count("event: end") == 1 and '"status":"succeeded"' in text
            page = client.get(f"/api/projects/{project}/frames").json()
            assert page["total"] == 3
            image = client.get(f"/api/frames/{page['items'][0]['id']}/image")
            assert image.headers["content-type"] == "image/jpeg" and image.content[:2] == b"\xff\xd8"
    finally:
        service.close()


def test_worker_death_ends_its_job_process_and_the_queue_goes_on(quiet, folder):
    project, run = long_training(quiet)
    quiet.add_asset(project, "next.jpg", io.BytesIO(jpeg(99)))
    after = quiet.start_extract(project, s.ExtractRequest())
    keeper = worker.WorkerProcess(folder)
    keeper.start()
    try:
        wait_for(lambda: running(quiet, run.job_id), what="training to start")
        [child] = job_processes(folder)
        assert quiet.get_job(after.id).status == "queued"  # one job at a time
        keeper.process.kill()
        wait_for(lambda: not child.is_running() or child.status() == psutil.STATUS_ZOMBIE, 10, "the job process to end")
        assert wait_job(quiet, after.id).status == "succeeded"  # by the worker that took its place
        job = quiet.get_job(run.job_id)
        assert (job.status, job.message, ends(quiet, job.id)) == ("failed", "Interrupted", 1)
    finally:
        keeper.stop()


def test_crashed_job_process_is_reported_and_running_job_can_be_canceled(quiet, folder):
    project, first = long_training(quiet)
    second = quiet.create_run(project, s.RunCreate(config=first.config))
    keeper = worker.WorkerProcess(folder)
    keeper.start()
    try:
        wait_for(lambda: running(quiet, first.job_id), what="training to start")
        [child] = job_processes(folder)
        child.kill()
        job = wait_job(quiet, first.job_id)
        assert job.status == "failed" and "ended unexpectedly" in job.error

        wait_for(lambda: running(quiet, second.job_id), what="the next training to start")
        quiet.cancel_job(second.job_id)
        assert wait_job(quiet, second.job_id).status == "canceled"
        assert ends(quiet, first.job_id) == ends(quiet, second.job_id) == 1

        third = quiet.create_run(project, s.RunCreate(config=first.config))
        wait_for(lambda: running(quiet, third.job_id), what="the third training to start")
        quiet.delete_project(project)  # stops the job before anything is removed
        with pytest.raises(NotFound):
            quiet.get_job(third.job_id)
        assert not (folder / "projects" / project).exists()
        wait_for(lambda: not job_processes(folder), 10, "the job process to end")
    finally:
        keeper.stop()


def test_a_job_that_ignores_cancel_is_killed(quiet, folder, monkeypatch):
    monkeypatch.setattr(worker, "CANCEL_GRACE_SECONDS", 1)
    _, run = long_training(quiet)
    with quiet.db.write() as session:
        job = q.claim(session)
    thread = threading.Thread(target=worker.supervise, args=(quiet.db, job, folder))
    thread.start()
    wait_for(lambda: running(quiet, run.job_id), what="training to start")
    [child] = job_processes(folder)
    with quiet.db.write():  # so that it does not freeze with the write lock in its hands, which would block us too
        child.suspend()  # hangs, like a stuck GPU driver
        wait_for(lambda: child.status() == psutil.STATUS_STOPPED, 5, "the job process to freeze")
    quiet.cancel_job(run.job_id)
    thread.join(20)
    assert not thread.is_alive() and not job_processes(folder)
    assert (quiet.get_job(run.job_id).status, ends(quiet, run.job_id)) == ("canceled", 1)


HOLDS_THE_LOCK = """
import pathlib, sqlite3, sys, time
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute("BEGIN IMMEDIATE")
pathlib.Path(sys.argv[2]).touch()
time.sleep(60)
"""


def test_a_job_that_hangs_with_the_write_lock_can_be_canceled(quiet, folder, monkeypatch):
    """Nobody can write while it hangs, so the request to stop it must not depend on a write."""
    monkeypatch.setattr(worker, "CANCEL_GRACE_SECONDS", 1)
    project = quiet.create_project(s.ProjectCreate(name="p")).id
    with quiet.db.write() as session:
        q.enqueue(session, project, s.JobKind.suggest, {})
        job = q.claim(session)
    held = folder / "held"
    command = [sys.executable, "-c", HOLDS_THE_LOCK, str(folder / "alt.db"), str(held)]
    monkeypatch.setattr(worker, "module_command", lambda *_: command)
    thread = threading.Thread(target=worker.supervise, args=(quiet.db, job, folder), daemon=True)
    thread.start()
    wait_for(held.exists, what="the job to take the lock")
    assert quiet.get_job(job.id).status == "running"  # reading still works
    started = time.monotonic()
    assert quiet.cancel_job(job.id).status in ("running", "canceled")
    assert time.monotonic() - started < 15
    thread.join(10)
    assert not thread.is_alive()
    assert (quiet.get_job(job.id).status, ends(quiet, job.id)) == ("canceled", 1)
    quiet.create_project(s.ProjectCreate(name="writing works again"))
    with pytest.raises(Conflict):
        quiet.cancel_job(job.id)


ORPHAN = """
import subprocess, sys
children = [subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]) for _ in range(2)]
open(sys.argv[1], "w").write(" ".join(str(child.pid) for child in children))
"""


def test_children_of_a_job_that_exits_at_once_do_not_outlive_it(db, folder, monkeypatch):
    """The job is gone before the worker looks for the first time, so its children have no parent to be found by."""
    job_id = queue_job(db)
    with db.write() as session:
        job = q.claim(session)
        reserve(session, "projects/p/frames/half", JOB)
    pids = folder / "pids"
    monkeypatch.setattr(worker, "module_command", lambda *_: [sys.executable, "-c", ORPHAN, str(pids)])
    settled_with = []
    original = worker.settle

    def settle(*args, **options):
        children = [int(pid) for pid in pids.read_text().split()]
        settled_with.extend(pid for pid in children if psutil.pid_exists(pid) and not gone(psutil.Process(pid)))
        original(*args, **options)

    monkeypatch.setattr(worker, "settle", settle)
    worker.supervise(db, job, folder)
    assert len(pids.read_text().split()) == 2 and settled_with == []
    with db.read() as session:
        assert session.get(JobRow, job_id).status == "failed"
        assert session.scalar(select(TrashRow)).writer is None  # its half-made files may be cleaned up now


def test_the_next_job_waits_for_a_process_that_does_not_stop(db, folder, monkeypatch, capsys):
    queue_job(db)
    with db.write() as session:
        job = q.claim(session)
    answers = [False, False, True]

    class Stubborn(ProcessTree):
        def stop(self, timeout):
            with db.write() as session:
                assert q.claim(session) is None and session.get(JobRow, job.id).status == "running"
            return super().stop(timeout) and answers.pop(0)

    monkeypatch.setattr(worker, "ProcessTree", Stubborn)
    monkeypatch.setattr(worker, "module_command", lambda *_: [sys.executable, "-c", ""])
    worker.supervise(db, job, folder)
    assert answers == [] and capsys.readouterr().err.count("does not stop") == 2


def test_windows_job_object_structures_have_the_documented_size():
    """All that can be checked of windows_job.py on another system. Sizes for 64-bit Windows."""
    found = [ctypes.sizeof(t) for t in (windows_job.BasicLimits, windows_job.ExtendedLimits, windows_job.Accounting)]
    assert found == [64, 144, 48]


def test_a_second_worker_refuses_to_start(quiet, folder):
    lock = ProcessLock(folder / worker.WORKER_LOCK)
    assert lock.acquire()
    process = start_module("alt.worker", "--data-dir", str(folder))
    assert process.wait(20) == worker.ANOTHER_WORKER
    lock.release()


def test_a_new_worker_waits_for_the_old_job_process(folder):
    lock = ProcessLock(folder / JOB_LOCK)
    assert lock.acquire()
    thread = threading.Thread(target=worker.wait_for_old_job, args=(folder,), daemon=True)
    thread.start()
    thread.join(0.5)
    assert thread.is_alive()
    lock.release()
    thread.join(5)
    assert not thread.is_alive()


# --------------------------------------------------------------------------- the queue on its own


@pytest.fixture
def db(folder):
    db = Database(folder / "alt.db")
    with db.write() as session:
        session.add(ProjectRow(id="p", name="p"))
    yield db
    db.close()


def queue_job(db, kind=s.JobKind.suggest) -> str:
    with db.write() as session:
        return q.enqueue(session, "p", kind, {}).id


def test_competing_workers_get_one_job_between_them(db):
    first, second = queue_job(db), queue_job(db)
    barrier = threading.Barrier(8)

    def compete(_):
        barrier.wait()
        with db.write() as session:
            job = q.claim(session)
            return job and job.id

    with ThreadPoolExecutor(8) as pool:
        won = [id_ for id_ in pool.map(compete, range(8)) if id_]
    assert won == [first]
    with pytest.raises(IntegrityError), db.write() as session:  # not even by going around claim()
        session.get(JobRow, second).status = "running"


def test_cancel_and_completion_at_the_same_moment_give_one_end(db):
    for _ in range(25):
        job_id = queue_job(db)
        with db.write() as session:
            attempt = q.claim(session).attempt
        barrier = threading.Barrier(2)

        def cancel(job_id=job_id, barrier=barrier):
            barrier.wait()
            try:
                with db.write() as session:
                    q.cancel(session, session.get(JobRow, job_id))
            except Conflict:
                pass  # it had just finished

        def complete(job_id=job_id, attempt=attempt, barrier=barrier):
            barrier.wait()
            with db.write() as session:
                job = q.owned(session, job_id, attempt)
                status = s.JobStatus.canceled if job.cancel_requested else s.JobStatus.succeeded
                q.finish(session, job, status, "Done")

        with ThreadPoolExecutor(2) as pool:
            for future in [pool.submit(cancel), pool.submit(complete)]:
                future.result()
        with db.read() as session:
            events = q.events(session, session.get(JobRow, job_id), 0)
        assert [e.type for e in events].count("end") == 1 and events[-1].type == "end"


def test_queued_job_is_canceled_at_once_and_never_claimed(db):
    job_id = queue_job(db)
    with db.write() as session:
        q.cancel(session, session.get(JobRow, job_id))
    with db.write() as session:
        assert session.get(JobRow, job_id).status == "canceled"
        assert q.claim(session) is None
        with pytest.raises(Conflict):
            q.cancel(session, session.get(JobRow, job_id))


def test_recovery_gives_up_after_a_few_attempts(db):
    job_id = queue_job(db)
    for attempt in range(1, q.MAX_ATTEMPTS + 1):
        with db.write() as session:
            assert q.claim(session).attempt == attempt
        with db.write() as session:
            assert q.recover(session) == 1
    with db.read() as session:
        job = session.get(JobRow, job_id)
        assert (job.status, job.message) == ("failed", "Interrupted")


def test_many_writers_wait_for_each_other(db, folder):
    """Two connections pools, like the server and a job process."""
    job_id = queue_job(db)
    other = Database(folder / "alt.db")

    def write(number):
        with (db if number % 2 else other).write() as session:
            q.emit(session, session.get(JobRow, job_id), "progress")

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(write, range(200)))
    with db.read() as session:
        seqs = session.scalars(select(JobEventRow.seq).where(JobEventRow.job_id == job_id).order_by(JobEventRow.seq))
        assert list(seqs) == list(range(1, 202))
    other.close()


# --------------------------------------------------------------------------- processes and settings

PARENT = """
import subprocess, sys, time
helper = "import time; time.sleep(60)"
job = '''
import os, subprocess, sys, time
from alt.processes import exit_with_parent
exit_with_parent(int(sys.argv[1]))
child = subprocess.Popen([sys.executable, "-c", sys.argv[2]])
print(os.getpid(), child.pid, flush=True)
time.sleep(60)
'''
import os
subprocess.Popen([sys.executable, "-c", job, str(os.getpid()), helper])
time.sleep(60)
"""


def gone(process: psutil.Process) -> bool:
    try:
        return not process.is_running() or process.status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def test_helpers_of_a_job_do_not_outlive_a_killed_worker():
    """Such as PyTorch data loaders, which would keep the GPU busy."""
    parent = subprocess.Popen([sys.executable, "-c", PARENT], stdout=subprocess.PIPE, text=True)
    job, helper = (psutil.Process(int(pid)) for pid in parent.stdout.readline().split())
    parent.kill()
    parent.wait()
    wait_for(lambda: gone(job) and gone(helper), 10, "both processes to end")


def test_kill_all_takes_the_whole_tree():
    parent = subprocess.Popen([sys.executable, "-c", PARENT], stdout=subprocess.PIPE, text=True)
    parent.stdout.readline()
    tree = descendants(parent.pid)
    assert len(tree) == 2
    kill_all(tree, timeout=1)
    assert all(gone(p) for p in tree)
    parent.kill()
    parent.wait()


def test_data_folder_is_absolute_and_short_enough_for_windows(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert data_folder("data", windows=True) == tmp_path / "data"
    with pytest.raises(ValueError, match="ALT_DATA_DIR"):
        data_folder(tmp_path / ("x" * 130), windows=True)


def test_longest_stored_path_fits_the_windows_limit(quiet, folder):
    project = quiet.create_project(s.ProjectCreate(name="p")).id
    add_images(quiet, project, 1)
    longest = max(len(str(p.relative_to(folder))) for p in folder.rglob("*"))
    assert longest <= 130
    assert len(frames(quiet, project)) == 1
