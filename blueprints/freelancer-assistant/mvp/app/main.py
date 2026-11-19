"""FastAPI app: save your profile, paste a job post, read the fit score, edit the proposal, track follow-ups.

Run:  uvicorn --factory app.main:create_app --env-file .env --reload
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from concurrent.futures import Executor
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

import anthropic
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from .config import SAMPLES_DIR, Settings, load_settings
from .db import Database
from .llm import AgentError, describe_api_error
from .profile import Profile
from .service import FreelanceService

logger = logging.getLogger("freelance")
STATIC_DIR = Path(__file__).resolve().parent / "static"


class NewJob(BaseModel):
    post_text: str = Field(min_length=1, max_length=100_000)  # the real limit is FREELANCE_MAX_POST_CHARS
    platform: str = Field(default="", max_length=40)
    url: str = Field(default="", max_length=300)
    client_timezone: str = Field(default="", max_length=60)


class ProposalEdit(BaseModel):
    text: str = Field(max_length=20_000)


class MarkSent(BaseModel):
    sent_on: date | None = None


class StageChange(BaseModel):
    stage: Literal["new", "sent", "replied", "won", "lost", "skipped"]


class FollowUpUpdate(BaseModel):
    text: str | None = Field(default=None, max_length=5000)
    status: Literal["done", "skipped"] | None = None


def sample_files() -> dict[str, Path]:
    """The sample files the UI may load. Only these names are served: never a path from the request."""
    if not SAMPLES_DIR.is_dir():
        return {}
    return {p.name: p for p in sorted(SAMPLES_DIR.iterdir()) if p.suffix in (".txt", ".json") and p.is_file()}


def create_app(
    settings: Settings | None = None,
    client: Any | None = None,
    executor: Executor | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.db_path)
    db.init()
    interrupted = db.fail_interrupted()
    if interrupted:
        logger.warning("Marked %d interrupted analysis job(s) as failed", interrupted)

    extra = {"clock": clock} if clock else {}
    service = FreelanceService(lambda: client or anthropic.Anthropic(), settings, db, executor=executor, **extra)
    app = FastAPI(title="Freelancer Assistant (MVP)", version="0.1.0")

    def fail(exc: Exception) -> HTTPException:
        if isinstance(exc, AgentError):
            return HTTPException(status_code=exc.status, detail=exc.message)
        described = describe_api_error(exc)
        if described is None:
            raise exc
        return HTTPException(status_code=described[0], detail=described[1])

    def call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Run a service method; turn our errors and Claude API errors into clear HTTP errors."""
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - fail() re-raises anything it doesn't recognise
            raise fail(exc) from None

    def detail_or_404(job_id: str) -> dict[str, Any]:
        job = service.detail(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Unknown job")
        return job

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "model": settings.model, "follow_up_days": list(settings.follow_up_days)}

    # ---------- profile ----------

    @app.get("/api/profile")
    def get_profile() -> dict[str, Any]:
        profile = call(service.profile)
        return {"profile": profile.model_dump() if profile else None}

    @app.put("/api/profile")
    def put_profile(profile: Profile) -> dict[str, Any]:
        return {"profile": service.save_profile(profile)}

    @app.get("/api/samples")
    def list_samples() -> dict[str, Any]:
        return {"samples": list(sample_files())}

    @app.get("/api/samples/{name}", response_model=None)
    def get_sample(name: str) -> Any:
        path = sample_files().get(name)
        if path is None:
            raise HTTPException(status_code=404, detail="Unknown sample")
        text = path.read_text(encoding="utf-8")
        return json.loads(text) if path.suffix == ".json" else PlainTextResponse(text)

    # ---------- jobs ----------

    @app.post("/api/jobs", status_code=202)
    def create_job(job: NewJob) -> dict[str, Any]:
        job_id = call(service.create, **job.model_dump())
        return detail_or_404(job_id)

    @app.get("/api/jobs")
    def list_jobs() -> dict[str, Any]:
        return {"jobs": db.list_jobs()}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        return detail_or_404(job_id)

    @app.post("/api/jobs/{job_id}/retry", status_code=202)
    def retry(job_id: str) -> dict[str, Any]:
        call(service.retry, job_id)
        return detail_or_404(job_id)

    @app.put("/api/jobs/{job_id}/proposal")
    def edit_proposal(job_id: str, edit: ProposalEdit) -> dict[str, Any]:
        """The human-in-the-loop step: the freelancer rewrites the draft; code checks it again."""
        return call(service.update_proposal, job_id, edit.text)

    @app.post("/api/jobs/{job_id}/mark-sent")
    def mark_sent(job_id: str, body: MarkSent) -> dict[str, Any]:
        """The freelancer applied on the platform themselves. This app never sends anything."""
        return call(service.mark_sent, job_id, body.sent_on)

    @app.post("/api/jobs/{job_id}/stage")
    def change_stage(job_id: str, body: StageChange) -> dict[str, Any]:
        return call(service.set_stage, job_id, body.stage)

    @app.delete("/api/jobs/{job_id}", status_code=204)
    def delete_job(job_id: str) -> Response:
        """Deletes the job post, its analysis, the proposal and its reminders."""
        if not service.delete(job_id):
            raise HTTPException(status_code=404, detail="Unknown job")
        return Response(status_code=204)

    # ---------- follow-ups ----------

    @app.get("/api/follow-ups/due")
    def due() -> dict[str, Any]:
        return {"today": call(service.today).isoformat(), "due": call(service.due_follow_ups)}

    @app.post("/api/jobs/{job_id}/follow-ups/{number}/draft")
    def draft_follow_up(job_id: str, number: int) -> dict[str, Any]:
        return call(service.draft_follow_up, job_id, number)

    @app.patch("/api/jobs/{job_id}/follow-ups/{number}")
    def update_follow_up(job_id: str, number: int, body: FollowUpUpdate) -> dict[str, Any]:
        return call(service.update_follow_up, job_id, number, text=body.text, status=body.status)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app
