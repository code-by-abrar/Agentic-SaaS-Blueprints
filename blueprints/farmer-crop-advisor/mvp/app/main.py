"""FastAPI app: chat API for farmers (photos + text), the expert review queue, demo page.

Run:  uvicorn --factory app.main:create_app --env-file .env --reload
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import anthropic
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .agent import CropAdvisorAgent
from .config import Settings, load_settings
from .db import Database
from .guide import Guide
from .photos import PhotoError, ProcessedPhoto, decode_base64, prepare_photo

logger = logging.getLogger("advisor")
STATIC_DIR = Path(__file__).resolve().parent / "static"
CASE_STATUSES = ("advised", "expert_review", "reviewed")


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(default="", max_length=2000)
    # Base64 photos (plain or "data:image/...;base64,..."). The page shrinks them before upload.
    images: list[str] = Field(default_factory=list, max_length=10)


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    photo_ids: list[str]
    cards: list[dict[str, Any]]
    usage: dict[str, int]


class ReviewRequest(BaseModel):
    note: str = Field(min_length=1, max_length=2000)


def create_app(settings: Settings | None = None, client: Any | None = None) -> FastAPI:
    settings = settings or load_settings()
    guide = Guide.load(settings.guide_path)
    db = Database(settings.db_path)
    db.init()

    app = FastAPI(title="Farmer Crop Advisor (MVP)", version="0.1.0")
    agent_holder: dict[str, CropAdvisorAgent] = {}

    def get_agent() -> CropAdvisorAgent:
        # Created on first use, so the app (and /health) starts even before an API key is set.
        if "agent" not in agent_holder:
            agent_holder["agent"] = CropAdvisorAgent(client or anthropic.Anthropic(), settings, db, guide)
        return agent_holder["agent"]

    def process_photos(images: list[str]) -> list[ProcessedPhoto]:
        if len(images) > settings.max_images_per_message:
            raise HTTPException(
                status_code=422, detail=f"Send at most {settings.max_images_per_message} photos in one message."
            )
        try:
            return [
                prepare_photo(
                    decode_base64(image), max_bytes=settings.max_image_bytes, max_edge=settings.max_image_edge
                )
                for image in images
            ]
        except PhotoError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "model": settings.model, "crops": len(guide.crops), "problems": len(guide.problems)}

    @app.get("/api/guide")
    def guide_summary() -> dict[str, Any]:
        """What the service covers, so the page can tell farmers before they send a photo."""
        return {
            "about": guide.about,
            "crops": [
                {
                    "id": crop.id,
                    "name": crop.name,
                    "problems": [p.title for p in guide.problems_for(crop.id) if p.crop == crop.id],
                }
                for crop in guide.crops.values()
            ],
            "any_crop": [p.title for p in guide.problems.values() if p.crop == "any"],
        }

    @app.post("/api/chat", response_model=ChatResponse)
    def chat(request: ChatRequest) -> ChatResponse:
        text = request.message.strip()
        if not text and not request.images:
            raise HTTPException(status_code=422, detail="Send a photo or a message.")
        # Check every photo before anything is stored or sent.
        photos = process_photos(request.images)

        conversation_id = request.conversation_id
        if conversation_id is None:
            conversation_id = db.create_conversation()
        elif not db.conversation_exists(conversation_id):
            raise HTTPException(status_code=404, detail="Unknown conversation_id")

        new = {p.sha256 for p in photos if not db.has_photo(conversation_id, p.sha256)}
        if db.count_photos(conversation_id) + len(new) > settings.max_photos_per_conversation:
            raise HTTPException(
                status_code=422,
                detail=f"This conversation already has {settings.max_photos_per_conversation} photos. "
                "Start a new conversation for a new photo.",
            )
        photo_ids = list(dict.fromkeys(db.add_photo(conversation_id, p) for p in photos))

        try:
            reply = get_agent().reply(conversation_id, text, photo_ids)
        # Most specific first: each failure gets its own status code and message.
        except anthropic.AuthenticationError:
            raise HTTPException(status_code=500, detail="Claude API key is invalid. Check ANTHROPIC_API_KEY.")
        except anthropic.RateLimitError:
            raise HTTPException(status_code=503, detail="We are busy right now. Please try again in a moment.")
        except anthropic.APIStatusError as exc:
            logger.exception("Claude API error")
            raise HTTPException(status_code=502, detail=f"Claude API error ({exc.status_code}). Please try again.")
        except anthropic.APIConnectionError:
            logger.exception("Could not reach the Claude API")
            raise HTTPException(status_code=502, detail="Could not reach the Claude API. Please try again.")
        except TypeError as exc:
            if "authentication" not in str(exc).lower():
                raise
            raise HTTPException(status_code=500, detail="No Claude API key found. Set ANTHROPIC_API_KEY in .env.")

        return ChatResponse(
            conversation_id=conversation_id, reply=reply.text, photo_ids=photo_ids, cards=reply.cards, usage=reply.usage
        )

    @app.get("/api/conversations/{conversation_id}/cases")
    def conversation_cases(conversation_id: str) -> dict[str, Any]:
        """The farmer's page polls this to show expert answers when they arrive."""
        if not db.conversation_exists(conversation_id):
            raise HTTPException(status_code=404, detail="Unknown conversation_id")
        return {"cases": [_farmer_view(c) for c in db.cases_for(conversation_id)]}

    # ---------- expert queue (in production this sits behind the expert's login) ----------

    @app.get("/api/cases")
    def cases(status: str | None = Query(default=None)) -> dict[str, Any]:
        if status is not None and status not in CASE_STATUSES:
            raise HTTPException(status_code=422, detail=f"status must be one of {list(CASE_STATUSES)}")
        return {"cases": [_expert_view(c, db) for c in db.list_cases(status)]}

    @app.get("/api/cases/{case_id}")
    def case_detail(case_id: str) -> dict[str, Any]:
        case = db.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Unknown case")
        return _expert_view(case, db)

    @app.post("/api/cases/{case_id}/review")
    def review(case_id: str, request: ReviewRequest) -> dict[str, Any]:
        """The human-in-the-loop step: an agriculture expert answers a case the agent couldn't close."""
        case = db.get_case(case_id)
        if case is None:
            raise HTTPException(status_code=404, detail="Unknown case")
        if not db.review_case(case_id, request.note.strip()):
            raise HTTPException(status_code=409, detail=f"Case is {case['status']}, not waiting for an expert")
        return _expert_view(db.get_case(case_id), db)

    @app.get("/api/photos/{photo_id}")
    def photo(photo_id: str) -> Response:
        stored = db.get_photo(photo_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Unknown photo")
        return Response(content=stored["data"], media_type=stored["media_type"], headers={"Cache-Control": "no-store"})

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


def _farmer_view(case: dict[str, Any]) -> dict[str, Any]:
    return {**case["card"], "status": case["status"], "expert_note": case["expert_note"]}


def _expert_view(case: dict[str, Any], db: Database) -> dict[str, Any]:
    return {
        "case_id": case["id"],
        "conversation_id": case["conversation_id"],
        "kind": case["kind"],
        "status": case["status"],
        "crop": case["crop"],
        "problem_id": case["problem_id"],
        "confidence": case["confidence"],
        "observed_signs": case["observed_signs"],
        "farmer_text": case["farmer_text"],
        "card": case["card"],
        "expert_note": case["expert_note"],
        "created_at": case["created_at"],
        "reviewed_at": case["reviewed_at"],
        "photo_ids": db.photo_ids(case["conversation_id"]),
    }
