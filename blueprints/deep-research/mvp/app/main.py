"""FastAPI app: create a research plan, approve it, follow progress, read the report.

Run:  uvicorn --factory app.main:create_app --env-file .env --reload
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import Executor
from pathlib import Path
from typing import Any

import anthropic
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .config import Settings, load_settings
from .db import Database
from .llm import AgentError, describe_api_error
from .research import ResearchService

logger = logging.getLogger("research")
STATIC_DIR = Path(__file__).resolve().parent / "static"


class CreateRequest(BaseModel):
    question: str = Field(min_length=10, max_length=2000)


class StartRequest(BaseModel):
    # Leave out to keep the planner's sub-questions; send a list to replace them.
    sub_questions: list[str] | None = Field(default=None, max_length=20)


def create_app(
    settings: Settings | None = None,
    client: Any | None = None,
    executor: Executor | None = None,
    today: Any | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.db_path)
    db.init()
    interrupted = db.fail_interrupted_jobs()
    if interrupted:
        logger.warning("Marked %d interrupted research job(s) as failed", interrupted)

    app = FastAPI(title="Deep Research Agent (MVP)", version="0.1.0")
    holder: dict[str, ResearchService] = {}

    def service() -> ResearchService:
        # Created on first use, so the app (and /health) starts even before an API key is set.
        if "service" not in holder:
            holder["service"] = ResearchService(
                client or anthropic.Anthropic(), settings, db, executor=executor, today=today
            )
        return holder["service"]

    def detail_or_404(job_id: str) -> dict[str, Any]:
        job = service().job_detail(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Unknown research job")
        return job

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "model": settings.model, "worker_model": settings.worker_model}

    @app.post("/api/research", status_code=201)
    def create_research(request: CreateRequest) -> dict[str, Any]:
        """Plan only. Nothing is searched until the plan is approved with /start."""
        try:
            job_id = service().create_plan(request.question.strip())
        except AgentError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message)
        except (anthropic.APIError, TypeError) as exc:
            described = describe_api_error(exc)
            if described is None:
                raise
            if isinstance(exc, anthropic.APIStatusError) and described[0] == 502:
                logger.exception("Claude API error")
            raise HTTPException(status_code=described[0], detail=described[1])
        return detail_or_404(job_id)

    @app.post("/api/research/{job_id}/start", status_code=202)
    def start_research(job_id: str, request: StartRequest) -> dict[str, Any]:
        detail_or_404(job_id)
        try:
            service().start(job_id, request.sub_questions)
        except AgentError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message)
        return detail_or_404(job_id)

    @app.get("/api/research/{job_id}")
    def get_research(job_id: str) -> dict[str, Any]:
        return detail_or_404(job_id)

    @app.get("/api/research/{job_id}/tasks/{position}/transcript")
    def task_transcript(job_id: str, position: int) -> dict[str, Any]:
        """A worker's full conversation (searches, fetched pages, findings), for debugging and evals."""
        for task in db.list_tasks(job_id, with_transcript=True):
            if task["position"] == position:
                transcript = task.get("transcript_json")
                return {"question": task["question"], "messages": json.loads(transcript) if transcript else []}
        raise HTTPException(status_code=404, detail="Unknown task")

    @app.get("/api/research")
    def list_research() -> dict[str, Any]:
        return {"jobs": db.list_jobs()}

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app
