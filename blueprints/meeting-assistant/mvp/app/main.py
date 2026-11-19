"""FastAPI app: upload a recording or transcript, follow progress, review action items, export minutes.

Run:  uvicorn --factory app.main:create_app --env-file .env --reload
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import Executor
from datetime import date
from pathlib import Path
from typing import Any

import anthropic
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from .config import NOTES_LANGUAGES, Settings, load_settings
from .db import Database
from .llm import AgentError
from .service import MeetingService
from .transcribe import Transcriber, WhisperTranscriber

logger = logging.getLogger("meetings")
STATIC_DIR = Path(__file__).resolve().parent / "static"
LANGUAGE_RE = re.compile(r"^(auto|[a-z]{2,3})$")
MAX_ATTENDEES = 50
MAX_NAME_CHARS = 80
# Multipart overhead on top of the file itself (form fields, boundaries).
UPLOAD_SLACK_BYTES = 1_000_000


class ItemUpdate(BaseModel):
    task: str | None = Field(default=None, max_length=500)
    owner: str | None = Field(default=None, max_length=80)
    due_date: str | None = Field(default=None, max_length=10)
    status: str | None = None


class NewItem(BaseModel):
    task: str = Field(min_length=1, max_length=500)
    owner: str = Field(default="", max_length=80)
    due_date: str = Field(default="", max_length=10)


def parse_attendees(raw: str) -> list[str]:
    """Comma- or newline-separated names, cleaned up, without duplicates."""
    names: dict[str, str] = {}
    for part in re.split(r"[,\n;]", raw):
        name = " ".join(part.split())
        if name:
            if len(name) > MAX_NAME_CHARS:
                raise HTTPException(status_code=422, detail=f"Attendee names can be at most {MAX_NAME_CHARS} characters.")
            names.setdefault(name.casefold(), name)
    if len(names) > MAX_ATTENDEES:
        raise HTTPException(status_code=422, detail=f"At most {MAX_ATTENDEES} attendees.")
    return list(names.values())


def create_app(
    settings: Settings | None = None,
    client: Any | None = None,
    transcriber: Transcriber | None = None,
    executor: Executor | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.db_path)
    db.init()
    interrupted = db.fail_interrupted()
    if interrupted:
        logger.warning("Marked %d interrupted meeting job(s) as failed", interrupted)

    whisper = transcriber or WhisperTranscriber(settings)
    service = MeetingService(
        lambda: client or anthropic.Anthropic(), settings, db, whisper, executor=executor
    )
    app = FastAPI(title="Meeting Assistant (MVP)", version="0.1.0")

    def fail(exc: AgentError) -> HTTPException:
        return HTTPException(status_code=exc.status, detail=exc.message)

    def detail_or_404(meeting_id: str) -> dict[str, Any]:
        meeting = service.detail(meeting_id)
        if meeting is None:
            raise HTTPException(status_code=404, detail="Unknown meeting")
        return meeting

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "model": settings.model,
            "whisper_model": settings.whisper_model,
            "whisper_loaded": bool(getattr(whisper, "loaded", False)),
        }

    @app.post("/api/meetings", status_code=202)
    def create_meeting(
        request: Request,
        file: UploadFile = File(...),
        consent: bool = Form(False),
        title: str = Form("", max_length=200),
        meeting_date: str = Form("", max_length=10),
        attendees: str = Form("", max_length=5000),
        language: str = Form("auto", max_length=5),
        notes_language: str = Form("en", max_length=10),
    ) -> dict[str, Any]:
        # Recording people without their agreement is illegal in many places. The
        # uploader must confirm it; we store when they did (meetings.consent_at).
        if not consent:
            raise HTTPException(
                status_code=422,
                detail="Confirm that everyone in the meeting agreed to it being recorded and transcribed.",
            )
        # Refuse oversized uploads early when the client says how big they are.
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > settings.max_upload_bytes + UPLOAD_SLACK_BYTES:
            raise HTTPException(
                status_code=413, detail=f"The file is larger than {settings.max_upload_mb} MB (MEETING_MAX_UPLOAD_MB)."
            )
        if not LANGUAGE_RE.match(language):
            raise HTTPException(status_code=422, detail="language must be 'auto' or a language code such as 'en' or 'ur'.")
        if notes_language not in NOTES_LANGUAGES:
            raise HTTPException(status_code=422, detail=f"notes_language must be one of {list(NOTES_LANGUAGES)}")
        try:
            day = date.fromisoformat(meeting_date) if meeting_date.strip() else None
        except ValueError:
            raise HTTPException(status_code=422, detail="meeting_date must be YYYY-MM-DD.") from None

        try:
            meeting_id = service.create(
                filename=file.filename or "upload",
                source=file.file,
                title=" ".join(title.split()),
                meeting_date=day,
                attendees=parse_attendees(attendees),
                language=language,
                notes_language=notes_language,
            )
        except AgentError as exc:
            raise fail(exc)
        return detail_or_404(meeting_id)

    @app.get("/api/meetings")
    def list_meetings() -> dict[str, Any]:
        return {"meetings": db.list_meetings()}

    @app.get("/api/meetings/{meeting_id}")
    def get_meeting(meeting_id: str) -> dict[str, Any]:
        return detail_or_404(meeting_id)

    @app.post("/api/meetings/{meeting_id}/retry", status_code=202)
    def retry(meeting_id: str) -> dict[str, Any]:
        try:
            service.retry(meeting_id)
        except AgentError as exc:
            raise fail(exc)
        return detail_or_404(meeting_id)

    @app.patch("/api/meetings/{meeting_id}/action-items/{item_id}")
    def update_item(meeting_id: str, item_id: int, update: ItemUpdate) -> dict[str, Any]:
        """The human-in-the-loop step: accept, edit or reject what the AI proposed."""
        try:
            return service.update_item(meeting_id, item_id, update.model_dump(exclude_none=True))
        except AgentError as exc:
            raise fail(exc)

    @app.post("/api/meetings/{meeting_id}/action-items", status_code=201)
    def add_item(meeting_id: str, item: NewItem) -> dict[str, Any]:
        try:
            return service.add_item(meeting_id, item.task, item.owner, item.due_date)
        except AgentError as exc:
            raise fail(exc)

    @app.get("/api/meetings/{meeting_id}/export.md")
    def export(meeting_id: str) -> PlainTextResponse:
        try:
            text = service.export_markdown(meeting_id)
        except AgentError as exc:
            raise fail(exc)
        return PlainTextResponse(
            text,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{meeting_id}-minutes.md"'},
        )

    @app.delete("/api/meetings/{meeting_id}", status_code=204)
    def delete(meeting_id: str) -> Response:
        """Deletes the meeting, its transcript, its action items and any stored audio."""
        if not service.delete(meeting_id):
            raise HTTPException(status_code=404, detail="Unknown meeting")
        return Response(status_code=204)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app
