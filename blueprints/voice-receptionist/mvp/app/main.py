"""FastAPI app: talk to the receptionist in the browser, and see bookings and callbacks at the front desk.

Run:  uvicorn --factory app.main:create_app --env-file .env --reload
"""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path
from typing import Any

import anthropic
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .business import Business, load_business
from .config import CALLER_LANGUAGES, Settings, load_settings
from .db import Database
from .llm import AgentError
from .service import CallService, Clock
from .transcribe import SpeechToText, WhisperSpeechToText

logger = logging.getLogger("reception")
STATIC_DIR = Path(__file__).resolve().parent / "static"
# Multipart overhead on top of the clip itself (form fields, boundaries).
UPLOAD_SLACK_BYTES = 100_000


class NewCall(BaseModel):
    language: str = "en"


def create_app(
    settings: Settings | None = None,
    client: Any | None = None,
    stt: SpeechToText | None = None,
    business: Business | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    business = business or load_business(settings.business_file)
    db = Database(settings.db_path)
    db.init()
    speech = stt or WhisperSpeechToText(settings)
    service = CallService(lambda: client or anthropic.Anthropic(), settings, db, business, speech, clock=clock)
    app = FastAPI(title="Voice Receptionist (MVP)", version="0.1.0")

    def fail(exc: AgentError) -> HTTPException:
        return HTTPException(status_code=exc.status, detail=exc.message)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "model": settings.model,
            "effort": settings.effort,
            "business": business.name,
            "whisper_model": settings.whisper_model,
            "whisper_loaded": bool(getattr(speech, "loaded", False)),
        }

    @app.get("/api/business")
    def business_info() -> dict[str, Any]:
        return {
            "name": business.name,
            "city": business.city,
            "currency": business.currency,
            "bays": business.bays,
            "timezone": business.timezone,
            "today": service.today().isoformat(),
            "services": [
                {"id": s.id, "name": s.name, "minutes": s.minutes, "price": s.price, "price_note": s.price_note}
                for s in business.services.values()
            ],
            "facts": business.describe(),
        }

    @app.post("/api/calls", status_code=201)
    def start_call(body: NewCall) -> dict[str, Any]:
        if body.language not in CALLER_LANGUAGES:
            raise HTTPException(status_code=422, detail=f"language must be one of {sorted(CALLER_LANGUAGES)}")
        return service.start_call(body.language)

    @app.get("/api/calls")
    def list_calls() -> dict[str, Any]:
        return {"calls": db.list_calls()}

    @app.get("/api/calls/{call_id}")
    def get_call(call_id: str) -> dict[str, Any]:
        try:
            return service.detail(call_id)
        except AgentError as exc:
            raise fail(exc)

    @app.post("/api/calls/{call_id}/turns")
    def take_turn(
        call_id: str,
        request: Request,
        text: str = Form("", max_length=5000),
        audio: UploadFile | None = File(None),
    ) -> dict[str, Any]:
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > settings.max_upload_bytes + UPLOAD_SLACK_BYTES:
            raise HTTPException(status_code=413, detail="That recording is too large.")
        if audio is not None and text.strip():
            raise HTTPException(status_code=422, detail="Send either audio or text, not both.")
        if audio is None and not text.strip():
            raise HTTPException(status_code=422, detail="Say or type something first.")
        try:
            if audio is not None:
                return service.take_turn(call_id, audio=(audio.filename or "clip.webm", audio.file))
            return service.take_turn(call_id, text=text)
        except AgentError as exc:
            raise fail(exc)

    @app.post("/api/calls/{call_id}/end")
    def end_call(call_id: str) -> dict[str, Any]:
        try:
            return service.end_call(call_id)
        except AgentError as exc:
            raise fail(exc)

    @app.get("/api/bookings")
    def bookings(day: str = "") -> dict[str, Any]:
        try:
            parsed = date.fromisoformat(day) if day else service.today()
        except ValueError:
            raise HTTPException(status_code=422, detail="day must be YYYY-MM-DD.") from None
        return service.day_sheet(parsed)

    @app.get("/api/callbacks")
    def callbacks(status: str = "open") -> dict[str, Any]:
        if status not in ("open", "done", "all"):
            raise HTTPException(status_code=422, detail="status must be open, done or all.")
        return {"callbacks": service.callbacks(None if status == "all" else status)}

    @app.post("/api/callbacks/{callback_id}/done")
    def callback_done(callback_id: int) -> dict[str, Any]:
        if not db.mark_callback_done(callback_id, service.now()):
            raise HTTPException(status_code=404, detail="No open callback with that id.")
        return {"ok": True}

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    app.state.service = service
    return app
