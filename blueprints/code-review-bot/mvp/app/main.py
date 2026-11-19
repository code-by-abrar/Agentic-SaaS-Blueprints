"""FastAPI app: review API, saved reviews, sample diffs and the review page.

Run:  uvicorn --factory app.main:create_app --env-file .env --reload
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import anthropic
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from .config import Settings, load_settings
from .db import Database
from .diff import parse_diff, to_json
from .reviewer import Reviewer, ReviewError

logger = logging.getLogger("review-bot")
STATIC_DIR = Path(__file__).resolve().parent / "static"


class ReviewRequest(BaseModel):
    title: str = Field(default="", max_length=200)
    diff: str = Field(min_length=1)


def claude_error(exc: Exception) -> HTTPException | None:
    """Turn an Anthropic SDK error into a clear HTTP error. Most specific first."""
    if isinstance(exc, anthropic.AuthenticationError):
        return HTTPException(500, "Claude API key is invalid. Check ANTHROPIC_API_KEY.")
    if isinstance(exc, anthropic.RateLimitError):
        return HTTPException(503, "Claude is rate limiting us right now. Please try again in a moment.")
    if isinstance(exc, anthropic.APIStatusError):
        logger.exception("Claude API error")
        return HTTPException(502, f"Claude API error ({exc.status_code}). Please try again.")
    if isinstance(exc, anthropic.APIConnectionError):
        logger.exception("Could not reach the Claude API")
        return HTTPException(502, "Could not reach the Claude API. Please try again.")
    if isinstance(exc, TypeError) and "authentication" in str(exc).lower():
        return HTTPException(500, "No Claude API key found. Set ANTHROPIC_API_KEY in .env.")
    return None


def create_app(settings: Settings | None = None, client: Any | None = None) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.db_path)
    db.init()

    app = FastAPI(title="Code Review Bot (MVP)", version="0.1.0")
    holder: dict[str, Reviewer] = {}

    def get_reviewer() -> Reviewer:
        # Created on first use, so the app (and /health) starts even before an API key is set.
        if "reviewer" not in holder:
            holder["reviewer"] = Reviewer(client or anthropic.Anthropic(), settings)
        return holder["reviewer"]

    def samples() -> dict[str, Path]:
        return {p.stem: p for p in sorted(settings.samples_dir.glob("*.diff"))}

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "model": settings.model, "effort": settings.effort}

    @app.post("/api/reviews", status_code=201)
    def create_review(request: ReviewRequest) -> dict[str, Any]:
        try:
            result = get_reviewer().review(request.diff, request.title)
        except ReviewError as exc:
            raise HTTPException(exc.status, exc.message) from exc
        except Exception as exc:
            mapped = claude_error(exc)
            if mapped is None:
                raise
            raise mapped from exc

        review_id = db.save_review(result, title=request.title)
        return {"id": review_id, "title": request.title.strip(), **result.to_dict(), "files": to_json(result.files)}

    @app.get("/api/reviews")
    def list_reviews() -> dict[str, Any]:
        """Saved reviews, newest first. In production this sits behind login."""
        return {"reviews": db.list_reviews()}

    @app.get("/api/reviews/{review_id}")
    def get_review(review_id: str) -> dict[str, Any]:
        review = db.get_review(review_id)
        if review is None:
            raise HTTPException(404, "Unknown review id")
        diff_text = review.pop("diff_text")
        return {**review, "files": to_json(parse_diff(diff_text))}

    @app.get("/api/samples")
    def list_samples() -> dict[str, list[str]]:
        return {"samples": list(samples())}

    @app.get("/api/samples/{name}", response_class=PlainTextResponse)
    def get_sample(name: str) -> str:
        path = samples().get(name)  # only names from the samples folder, never a user-given path
        if path is None:
            raise HTTPException(404, "Unknown sample")
        return path.read_text(encoding="utf-8")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app
