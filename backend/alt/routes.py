"""HTTP surface. No logic here: validate, call the service, return."""

from __future__ import annotations

import asyncio
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Header, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse

from . import schemas as s
from .interview import QUESTIONS
from .service import Service

SSE_POLL_SECONDS = 0.4

router = APIRouter(
    prefix="/api",
    responses={code: {"model": s.ErrorBody} for code in (404, 409, 422)},
)


def _service(request: Request) -> Service:
    return request.app.state.service


Svc = Annotated[Service, Depends(_service)]


def _binary(media_type: str) -> dict:
    return {200: {"content": {media_type: {"schema": {"type": "string", "format": "binary"}}}}}


# --------------------------------------------------------------------------- system


@router.get("/health", tags=["system"])
def get_health(svc: Svc) -> s.Health:
    return svc.health()


# --------------------------------------------------------------------------- projects & interview


@router.get("/projects", tags=["projects"])
def list_projects(svc: Svc) -> list[s.Project]:
    return svc.list_projects()


@router.post("/projects", status_code=201, tags=["projects"])
def create_project(svc: Svc, body: s.ProjectCreate) -> s.Project:
    return svc.create_project(body)


@router.get("/projects/{project_id}", tags=["projects"])
def get_project(svc: Svc, project_id: str) -> s.Project:
    return svc.get_project(project_id)


@router.patch("/projects/{project_id}", tags=["projects"])
def update_project(svc: Svc, project_id: str, body: s.ProjectUpdate) -> s.Project:
    return svc.update_project(project_id, body)


@router.delete("/projects/{project_id}", status_code=204, tags=["projects"])
def delete_project(svc: Svc, project_id: str) -> None:
    svc.delete_project(project_id)


@router.get("/interview/questions", tags=["interview"])
def list_interview_questions() -> list[s.InterviewQuestion]:
    return QUESTIONS


@router.get("/projects/{project_id}/spec", tags=["interview"])
def get_spec(svc: Svc, project_id: str) -> s.ProjectSpec:
    return svc.get_spec(project_id)


@router.put("/projects/{project_id}/spec", tags=["interview"])
def save_spec(svc: Svc, project_id: str, body: s.ProjectSpec) -> s.ProjectSpec:
    return svc.save_spec(project_id, body)


@router.post("/projects/{project_id}/suggestions", status_code=202, tags=["interview"])
def start_suggest(svc: Svc, project_id: str) -> s.Job:
    """Look at a sample of frames plus the saved spec and suggest classes."""
    return svc.start_suggest(project_id)


@router.get("/projects/{project_id}/suggestions", tags=["interview"])
def get_suggestions(svc: Svc, project_id: str) -> s.SuggestionResult:
    """Latest result; 404 until a suggest job has succeeded."""
    return svc.get_suggestions(project_id)


# --------------------------------------------------------------------------- assets & frames


@router.get("/projects/{project_id}/assets", tags=["assets"])
def list_assets(svc: Svc, project_id: str) -> list[s.Asset]:
    return svc.list_assets(project_id)


@router.post("/projects/{project_id}/assets", status_code=201, tags=["assets"])
def upload_asset(svc: Svc, project_id: str, file: Annotated[UploadFile, File()]) -> s.Asset:
    """One file per request, so the UI can show progress per file."""
    return svc.add_asset(project_id, file.filename or "upload", file.file)


@router.delete("/assets/{asset_id}", status_code=204, tags=["assets"])
def delete_asset(svc: Svc, asset_id: str) -> None:
    svc.delete_asset(asset_id)


@router.post("/projects/{project_id}/extract", status_code=202, tags=["assets"])
def start_extract(svc: Svc, project_id: str, body: s.ExtractRequest) -> s.Job:
    """Turn assets without frames into frames."""
    return svc.start_extract(project_id, body)


@router.get("/projects/{project_id}/frames", tags=["frames"])
def list_frames(
    svc: Svc,
    project_id: str,
    status: s.FrameStatus | None = None,
    is_seed: bool | None = None,
    class_id: str | None = None,
    sort: Annotated[Literal["index", "score"], Query(description="score = least confident first")] = "index",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> s.Page[s.Frame]:
    return svc.list_frames(
        project_id, status=status, is_seed=is_seed, class_id=class_id, sort=sort, offset=offset, limit=limit
    )


@router.get("/frames/{frame_id}", tags=["frames"])
def get_frame(svc: Svc, frame_id: str) -> s.Frame:
    return svc.get_frame(frame_id)


@router.patch("/frames/{frame_id}", tags=["frames"])
def update_frame(svc: Svc, frame_id: str, body: s.FrameUpdate) -> s.Frame:
    return svc.update_frame(frame_id, body)


@router.get("/frames/{frame_id}/image", tags=["frames"], response_class=FileResponse, responses=_binary("image/jpeg"))
def get_frame_image(svc: Svc, frame_id: str, size: Literal["full", "thumb"] = "full") -> FileResponse:
    return FileResponse(
        svc.frame_image(frame_id, size), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"}
    )


@router.post("/projects/{project_id}/seeds", tags=["frames"])
def select_seeds(svc: Svc, project_id: str, body: s.SeedSelectRequest) -> list[s.Frame]:
    """Pick the most varied frames as seeds, replacing seeds not labeled yet."""
    return svc.select_seeds(project_id, body)


# --------------------------------------------------------------------------- classes & annotations


@router.get("/projects/{project_id}/classes", tags=["classes"])
def list_classes(svc: Svc, project_id: str) -> list[s.LabelClass]:
    return svc.list_classes(project_id)


@router.post("/projects/{project_id}/classes", status_code=201, tags=["classes"])
def create_class(svc: Svc, project_id: str, body: s.ClassCreate) -> s.LabelClass:
    return svc.create_class(project_id, body)


@router.patch("/classes/{class_id}", tags=["classes"])
def update_class(svc: Svc, class_id: str, body: s.ClassUpdate) -> s.LabelClass:
    return svc.update_class(class_id, body)


@router.delete("/classes/{class_id}", status_code=204, tags=["classes"])
def delete_class(svc: Svc, class_id: str) -> None:
    """Also deletes every box of the class."""
    svc.delete_class(class_id)


@router.get("/frames/{frame_id}/annotations", tags=["annotations"])
def get_annotations(svc: Svc, frame_id: str) -> s.AnnotationSet:
    return svc.get_annotations(frame_id)


@router.put("/frames/{frame_id}/annotations", tags=["annotations"])
def save_annotations(svc: Svc, frame_id: str, body: s.AnnotationSave) -> s.AnnotationSet:
    """Replace all boxes. Frame becomes `labeled`, or `reviewed` if an engine had labeled it."""
    return svc.save_annotations(frame_id, body)


@router.get(
    "/projects/{project_id}/export",
    tags=["annotations"],
    response_class=FileResponse,
    responses=_binary("application/zip"),
)
def export_dataset(svc: Svc, project_id: str, format: Literal["coco", "yolo"] = "coco") -> FileResponse:
    return FileResponse(
        svc.export_dataset(project_id, format), media_type="application/zip", filename=f"dataset-{format}.zip"
    )


# --------------------------------------------------------------------------- auto-label & review


@router.post("/projects/{project_id}/calibrations", status_code=202, tags=["autolabel"])
def start_calibrate(svc: Svc, project_id: str, body: s.CalibrateRequest) -> s.Job:
    """Test prompts and thresholds against the labeled seeds, before labeling the rest."""
    return svc.start_calibrate(project_id, body)


@router.get("/projects/{project_id}/calibrations/latest", tags=["autolabel"])
def get_latest_calibration(svc: Svc, project_id: str) -> s.Calibration:
    return svc.latest_calibration(project_id)


@router.post("/projects/{project_id}/autolabel", status_code=202, tags=["autolabel"])
def start_autolabel(svc: Svc, project_id: str, body: s.AutoLabelRequest) -> s.Job:
    return svc.start_autolabel(project_id, body)


@router.post("/frames/{frame_id}/review", tags=["review"])
def review_frame(svc: Svc, frame_id: str, body: s.ReviewRequest) -> s.Frame:
    """accept -> reviewed, reject -> rejected (kept out of training), reopen -> auto."""
    return svc.review_frame(frame_id, body)


@router.post("/projects/{project_id}/review/bulk-accept", tags=["review"])
def bulk_accept(svc: Svc, project_id: str, body: s.BulkAcceptRequest) -> s.BulkAcceptResult:
    return svc.bulk_accept(project_id, body)


# --------------------------------------------------------------------------- training


@router.get("/projects/{project_id}/training/options", tags=["training"])
def get_training_options(svc: Svc, project_id: str) -> s.TrainingOptions:
    """Models, the recommended one, and the defaults behind the one-click Train button."""
    return svc.training_options(project_id)


@router.get("/projects/{project_id}/runs", tags=["training"])
def list_runs(svc: Svc, project_id: str) -> list[s.ModelRun]:
    return svc.list_runs(project_id)


@router.post("/projects/{project_id}/runs", status_code=202, tags=["training"])
def create_run(svc: Svc, project_id: str, body: s.RunCreate) -> s.ModelRun:
    return svc.create_run(project_id, body)


@router.get("/runs/{run_id}", tags=["training"])
def get_run(svc: Svc, run_id: str) -> s.ModelRun:
    return svc.get_run(run_id)


@router.get("/runs/{run_id}/metrics", tags=["training"])
def get_run_metrics(svc: Svc, run_id: str) -> list[s.EpochMetric]:
    return svc.run_metrics(run_id)


@router.get("/runs/{run_id}/report", tags=["training"])
def get_run_report(svc: Svc, run_id: str) -> s.RunReport:
    """409 conflict until the run has succeeded."""
    return svc.run_report(run_id)


@router.get("/runs/{run_id}/previews", tags=["training"])
def get_run_previews(svc: Svc, run_id: str) -> list[s.FramePrediction]:
    return svc.run_previews(run_id)


@router.get(
    "/runs/{run_id}/artifacts/{name}",
    tags=["training"],
    response_class=FileResponse,
    responses=_binary("application/octet-stream"),
)
def get_run_artifact(svc: Svc, run_id: str, name: str) -> FileResponse:
    return FileResponse(svc.run_artifact(run_id, name), media_type="application/octet-stream", filename=name)


@router.get("/runs/{run_id}/predictions", tags=["training"])
def list_predictions(svc: Svc, run_id: str) -> list[s.Prediction]:
    return svc.list_predictions(run_id)


@router.post("/runs/{run_id}/predictions", status_code=202, tags=["training"])
def start_prediction(svc: Svc, run_id: str, file: Annotated[UploadFile, File()]) -> s.Prediction:
    """Try the trained model on a new image or video."""
    return svc.start_prediction(run_id, file.filename or "upload", file.file)


@router.get(
    "/predictions/{prediction_id}/media",
    tags=["training"],
    response_class=FileResponse,
    responses=_binary("application/octet-stream"),
)
def get_prediction_media(svc: Svc, prediction_id: str) -> FileResponse:
    return FileResponse(svc.prediction_media(prediction_id))


# --------------------------------------------------------------------------- jobs


@router.get("/projects/{project_id}/jobs", tags=["jobs"])
def list_jobs(svc: Svc, project_id: str) -> list[s.Job]:
    """Newest first."""
    return svc.list_jobs(project_id)


@router.get("/jobs/{job_id}", tags=["jobs"])
def get_job(svc: Svc, job_id: str) -> s.Job:
    return svc.get_job(job_id)


@router.post("/jobs/{job_id}/cancel", tags=["jobs"])
def cancel_job(svc: Svc, job_id: str) -> s.Job:
    return svc.cancel_job(job_id)


@router.get("/jobs/{job_id}/events", tags=["jobs"])
def list_job_events(svc: Svc, job_id: str, after_seq: int = 0) -> list[s.JobEvent]:
    """Event history as plain JSON."""
    return svc.job_events(job_id, after_seq)


@router.get(
    "/jobs/{job_id}/stream",
    tags=["jobs"],
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {"schema": {"$ref": "#/components/schemas/JobEvent"}}}}},
)
async def stream_job_events(
    svc: Svc, request: Request, job_id: str, last_event_id: Annotated[str | None, Header()] = None
) -> StreamingResponse:
    """Server-Sent Events. `event:` is JobEvent.type, `data:` is a JobEvent, `id:` is seq.

    Replays history first, then follows live. After `end` the server closes the
    stream; the client must call `EventSource.close()` or the browser reconnects.
    """
    await run_in_threadpool(svc.get_job, job_id)  # 404 before the stream starts
    seq = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0

    async def events():
        nonlocal seq
        while not await request.is_disconnected():
            for event in await run_in_threadpool(svc.job_events, job_id, seq):
                seq = event.seq
                yield f"id: {event.seq}\nevent: {event.type}\ndata: {event.model_dump_json()}\n\n"
                if event.type == "end":
                    return
            await asyncio.sleep(SSE_POLL_SECONDS)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
