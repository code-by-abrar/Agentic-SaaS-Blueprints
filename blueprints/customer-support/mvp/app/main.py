"""FastAPI app: chat API, tickets view for human agents, and the demo chat page.

Run:  uvicorn --factory app.main:create_app --env-file .env --reload
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import anthropic
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .agent import SupportAgent
from .config import Settings, load_settings
from .db import Database
from .kb import KnowledgeBase

logger = logging.getLogger("support")
STATIC_DIR = Path(__file__).resolve().parent / "static"


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=4000)


class CitationOut(BaseModel):
    source: str
    title: str | None
    cited_text: str


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    citations: list[CitationOut]
    ticket_ids: list[str]
    escalated: bool
    usage: dict[str, int]


def create_app(settings: Settings | None = None, client: Any | None = None) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.db_path)
    db.init()
    db.seed_orders(settings.seed_path)
    kb = KnowledgeBase.from_directory(settings.kb_dir)

    app = FastAPI(title="Customer Support Agent (MVP)", version="0.1.0")
    agent_holder: dict[str, SupportAgent] = {}

    def get_agent() -> SupportAgent:
        # Created on first use, so the app (and /health) starts even before an API key is set.
        if "agent" not in agent_holder:
            agent_holder["agent"] = SupportAgent(client or anthropic.Anthropic(), settings, db, kb)
        return agent_holder["agent"]

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "model": settings.model, "kb_sections": len(kb.chunks)}

    @app.post("/api/chat", response_model=ChatResponse)
    def chat(request: ChatRequest) -> ChatResponse:
        conversation_id = request.conversation_id
        if conversation_id is None:
            conversation_id = db.create_conversation()
        elif not db.conversation_exists(conversation_id):
            raise HTTPException(status_code=404, detail="Unknown conversation_id")

        try:
            reply = get_agent().reply(conversation_id, request.message.strip())
        # Most specific first: each failure gets its own status code and message.
        except anthropic.AuthenticationError:
            raise HTTPException(status_code=500, detail="Claude API key is invalid. Check ANTHROPIC_API_KEY.")
        except anthropic.RateLimitError:
            raise HTTPException(status_code=503, detail="We're busy right now. Please try again in a moment.")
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
            conversation_id=conversation_id,
            reply=reply.text,
            citations=[CitationOut(source=c.source, title=c.title, cited_text=c.cited_text) for c in reply.citations],
            ticket_ids=reply.ticket_ids,
            escalated=reply.escalated,
            usage=reply.usage,
        )

    @app.get("/api/tickets")
    def tickets() -> dict[str, Any]:
        """Queue for human agents. In production this sits behind staff login."""
        return {"tickets": db.list_tickets()}

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app
