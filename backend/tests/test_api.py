from __future__ import annotations

import io
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from alt.app import create_app
from alt.export_openapi import TARGET, render
from alt.mock_service import MockService


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app(MockService(speed=0)), base_url="http://localhost") as client:
        yield client


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def finish(client, job):
    for _ in range(500):
        job = ok(client.get(f"/api/jobs/{job['id']}"))
        if job["status"] in ("succeeded", "failed", "canceled"):
            assert job["status"] == "succeeded", job
            return job
        time.sleep(0.01)
    raise AssertionError("job did not finish")


def png(size=(640, 480)):
    buffer = io.BytesIO()
    Image.new("RGB", size, "gray").save(buffer, "PNG")
    return buffer.getvalue()


def test_committed_contract_is_current():
    assert TARGET.read_text(encoding="utf-8") == render(), "run: python -m alt.export_openapi"


def test_full_flow_from_upload_to_report(client):
    project = ok(client.post("/api/projects", json={"name": "Uji"}), 201)["id"]
    base = f"/api/projects/{project}"
    ok(client.post(f"{base}/assets", files={"file": ("cam.mp4", b"video")}), 201)
    ok(client.post(f"{base}/assets", files={"file": ("foto.png", png())}), 201)
    finish(client, ok(client.post(f"{base}/extract", json={"fps": 2}), 202))
    frames = ok(client.get(f"{base}/frames"))
    assert frames["total"] == 25
    assert (
        client.get(f"/api/frames/{frames['items'][0]['id']}/image?size=thumb").headers["content-type"] == "image/jpeg"
    )

    ok(client.put(f"{base}/spec", json={"goal": "ppe", "objects": [{"name": "person"}], "priority": "accuracy"}))
    finish(client, ok(client.post(f"{base}/suggestions"), 202))
    found = ok(client.get(f"{base}/suggestions"))["classes"][0]
    person = ok(client.post(f"{base}/classes", json={"name": found["name"], "prompts": found["prompts"]}), 201)["id"]

    seeds = ok(client.post(f"{base}/seeds", json={"count": 5}))
    assert len(seeds) == 5
    for seed in seeds:
        body = {"revision": seed["revision"], "items": [{"class_id": person, "bbox": [100, 100, 50, 80]}]}
        assert ok(client.put(f"/api/frames/{seed['id']}/annotations", json=body))["status"] == "labeled"

    calibration = finish(client, ok(client.post(f"{base}/calibrations", json={}), 202))["result_id"]
    finish(client, ok(client.post(f"{base}/autolabel", json={"calibration_id": calibration}), 202))
    counts = ok(client.get(base))["counts"]
    assert (counts["labeled"], counts["auto"], counts["unlabeled"]) == (5, 20, 0)

    assert ok(client.get(f"{base}/training/options"))["recommended_model_id"] == "rfdetr-medium"
    run = ok(client.post(f"{base}/runs", json={"config": {"model_id": "rfdetr-nano", "epochs": 3}}), 202)
    assert client.get(f"/api/runs/{run['id']}/report").status_code in (200, 409)
    finish(client, {"id": run["job_id"]})
    assert ok(client.get(f"/api/runs/{run['id']}/report"))["confusion"]["labels"] == ["person", "background"]
    assert len(ok(client.get(f"/api/runs/{run['id']}/metrics"))) == 3

    prediction = ok(client.post(f"/api/runs/{run['id']}/predictions", files={"file": ("a.png", png())}), 202)
    finish(client, {"id": prediction["job_id"]})
    [prediction] = ok(client.get(f"/api/runs/{run['id']}/predictions"))
    assert client.get(prediction["media_url"]).status_code == 200


def demo(client):
    return next(p for p in ok(client.get("/api/projects")) if p["name"] == "Warehouse demo")


def test_demo_project_covers_every_step(client):
    project = demo(client)
    assert min(project["counts"][k] for k in ("seeds", "labeled", "auto", "reviewed")) > 0
    [run] = ok(client.get(f"/api/projects/{project['id']}/runs"))
    assert run["status"] == "succeeded"
    assert ok(client.get(f"/api/runs/{run['id']}/previews"))


def test_stale_save_is_refused_and_moved_auto_box_becomes_corrected(client):
    url = f"/api/projects/{demo(client)['id']}/frames?status=auto&sort=score"
    frame = next(f for f in ok(client.get(url))["items"] if f["box_count"] > 0)
    url = f"/api/frames/{frame['id']}/annotations"
    before = ok(client.get(url))
    items = [{k: box[k] for k in ("id", "class_id", "bbox")} for box in before["items"]]
    items[0]["bbox"] = [10, 10, 40, 40]
    after = ok(client.put(url, json={"revision": before["revision"], "items": items}))
    assert after["status"] == "reviewed"
    assert [box["source"] for box in after["items"]] == ["corrected"] + ["auto"] * (len(items) - 1)
    stale = client.put(url, json={"revision": before["revision"], "items": items})
    assert (stale.status_code, stale.json()["code"]) == (409, "conflict")


def relabel(client, project, calibration):
    body = {"engine": "zero_shot", "calibration_id": calibration, "relabel_auto": True}
    return client.post(f"/api/projects/{project}/autolabel", json=body)


def test_reopened_human_work_survives_a_relabel():
    with TestClient(create_app(MockService(speed=0)), base_url="http://localhost") as client:
        project = demo(client)["id"]
        waiting = ok(client.get(f"/api/projects/{project}/frames?status=auto&sort=score&limit=500"))["items"]
        moved, emptied, untouched = [f for f in waiting if f["box_count"] > 0][:3]
        saved = {}
        for frame, edit in (
            (moved, lambda items: [{**items[0], "bbox": [10, 10, 40, 40]}, *items[1:]]),
            (emptied, lambda _: []),
        ):
            url = f"/api/frames/{frame['id']}/annotations"
            before = ok(client.get(url))
            items = [{k: box[k] for k in ("id", "class_id", "bbox")} for box in before["items"]]
            saved[frame["id"]] = ok(client.put(url, json={"revision": before["revision"], "items": edit(items)}))
            ok(client.post(f"/api/frames/{frame['id']}/review", json={"action": "reopen"}))
        ok(client.post(f"/api/frames/{untouched['id']}/review", json={"action": "accept"}))
        ok(client.post(f"/api/frames/{untouched['id']}/review", json={"action": "reopen"}))
        machine = ok(client.get(f"/api/frames/{untouched['id']}/annotations"))

        calibration = ok(client.get(f"/api/projects/{project}/calibrations/latest"))["id"]
        finish(client, ok(relabel(client, project, calibration), 202))

        for frame_id, mine in saved.items():
            now = ok(client.get(f"/api/frames/{frame_id}/annotations"))
            assert (now["revision"], now["items"]) == (mine["revision"], mine["items"])
        # Accepting and reopening without an edit leaves nothing of a person's to protect.
        assert ok(client.get(f"/api/frames/{untouched['id']}/annotations"))["revision"] > machine["revision"]


def test_autolabel_stays_inside_its_project(client):
    mine = demo(client)["id"]
    calibration = ok(client.get(f"/api/projects/{mine}/calibrations/latest"))["id"]
    other = ok(client.post("/api/projects", json={"name": "Other"}), 201)["id"]
    ok(client.post(f"/api/projects/{other}/assets", files={"file": ("cam.mp4", b"video")}), 201)
    finish(client, ok(client.post(f"/api/projects/{other}/extract", json={"fps": 1}), 202))

    borrowed = relabel(client, other, calibration)
    assert (borrowed.status_code, borrowed.json()["code"]) == (404, "not_found")
    assert ok(client.get(f"/api/projects/{other}"))["counts"]["auto"] == 0

    foreign = ok(client.post(f"/api/projects/{other}/classes", json={"name": "cone"}), 201)["id"]
    body = {"engine": "zero_shot", "calibration_id": calibration, "thresholds": {foreign: 0.5}}
    refused = client.post(f"/api/projects/{mine}/autolabel", json=body)
    assert (refused.status_code, refused.json()["code"]) == (422, "invalid")


def test_seed_frames_wait_for_a_person(client):
    project = ok(client.post("/api/projects", json={"name": "Seeds"}), 201)["id"]
    base = f"/api/projects/{project}"
    ok(client.post(f"{base}/assets", files={"file": ("cam.mp4", b"video")}), 201)
    finish(client, ok(client.post(f"{base}/extract", json={"fps": 1}), 202))
    label = ok(client.post(f"{base}/classes", json={"name": "person"}), 201)["id"]
    first, *rest = ok(client.post(f"{base}/seeds", json={"count": 3}))
    item = {"class_id": label, "bbox": [10, 10, 40, 40]}
    ok(client.put(f"/api/frames/{first['id']}/annotations", json={"revision": first["revision"], "items": [item]}))

    finish(client, ok(client.post(f"{base}/autolabel", json={"engine": "active_loop"}), 202))

    counts = ok(client.get(base))["counts"]
    assert (counts["unlabeled"], counts["auto"]) == (len(rest), counts["frames"] - 3)
    assert {ok(client.get(f"/api/frames/{f['id']}"))["status"] for f in rest} == {"unlabeled"}


def test_stream_replays_and_resumes(client):
    project = demo(client)["id"]
    job = next(j for j in ok(client.get(f"/api/projects/{project}/jobs")) if j["kind"] == "train")
    text = client.get(f"/api/jobs/{job['id']}/stream").text
    assert text.count("event: metric") == 60
    assert text.rstrip().split("\n\n")[-1].splitlines()[1] == "event: end"
    last = int(text.rstrip().split("\n\n")[-1].splitlines()[0].removeprefix("id: "))
    resumed = client.get(f"/api/jobs/{job['id']}/stream", headers={"Last-Event-ID": str(last - 1)}).text
    assert resumed.count("event: ") == 1


def test_running_job_can_be_canceled():
    service = MockService(speed=1)
    with TestClient(create_app(service), base_url="http://localhost") as client:
        run = ok(
            client.post(f"/api/projects/{demo(client)['id']}/runs", json={"config": {"model_id": "rfdetr-nano"}}), 202
        )
        ok(client.post(f"/api/jobs/{run['job_id']}/cancel"))
        for _ in range(200):
            if ok(client.get(f"/api/runs/{run['id']}"))["status"] == "canceled":
                return
            time.sleep(0.02)
        raise AssertionError("not canceled")


def test_deleting_a_project_also_removes_its_predictions():
    """Finding 5, in the mock."""
    with TestClient(create_app(MockService(speed=0)), base_url="http://localhost") as client:
        project = demo(client)["id"]
        [run] = ok(client.get(f"/api/projects/{project}/runs"))
        prediction = ok(client.post(f"/api/runs/{run['id']}/predictions", files={"file": ("a.png", png())}), 202)
        finish(client, {"id": prediction["job_id"]})
        media = f"/api/predictions/{prediction['id']}/media"
        assert client.get(media).status_code == 200
        assert client.delete(f"/api/projects/{project}").status_code == 204
        assert client.get(media).status_code == 404


def test_errors_share_one_shape(client):
    for response, status, code in (
        (client.get("/api/projects/none"), 404, "not_found"),
        (client.post("/api/projects", json={"name": ""}), 422, "invalid"),
    ):
        assert (response.status_code, response.json()["code"]) == (status, code)
        assert response.json()["message"]


def test_other_hosts_are_refused(client):
    assert client.get("/api/health", headers={"host": "evil.example"}).status_code == 400
