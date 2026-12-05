"""FastAPI app: chat API for the shopkeeper, ledger views, pending confirmations, demo page.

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

from .agent import LedgerAgent
from .config import Settings, load_settings
from .db import Database
from .ledger import rupees

logger = logging.getLogger("ledger")
STATIC_DIR = Path(__file__).resolve().parent / "static"


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=2000)


class ReminderOut(BaseModel):
    customer_id: str
    customer_name: str
    text: str
    whatsapp_url: str | None


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    entry_ids: list[str]
    pending_entry_ids: list[str]
    reminders: list[ReminderOut]
    usage: dict[str, int]


def create_app(settings: Settings | None = None, client: Any | None = None) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.db_path)
    db.init()
    db.seed(settings.seed_path)

    app = FastAPI(title="Shop Credit Ledger (MVP)", version="0.1.0")
    agent_holder: dict[str, LedgerAgent] = {}

    def get_agent() -> LedgerAgent:
        # Created on first use, so the app (and /health) starts even before an API key is set.
        if "agent" not in agent_holder:
            agent_holder["agent"] = LedgerAgent(client or anthropic.Anthropic(), settings, db)
        return agent_holder["agent"]

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "model": settings.model, "customers": len(db.list_customers())}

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
            conversation_id=conversation_id,
            reply=reply.text,
            entry_ids=reply.entry_ids,
            pending_entry_ids=reply.pending_entry_ids,
            reminders=[ReminderOut(**r.__dict__) for r in reply.reminders],
            usage=reply.usage,
        )

    # ---------- ledger views (in production these sit behind the shopkeeper's login) ----------

    @app.get("/api/customers")
    def customers() -> dict[str, Any]:
        rows = db.list_customers()
        return {
            "customers": rows,
            "total_owed": sum(c["balance"] for c in rows if c["balance"] > 0),
        }

    @app.get("/api/customers/{customer_id}/entries")
    def customer_entries(customer_id: str) -> dict[str, Any]:
        customer = db.get_customer(customer_id)
        if customer is None:
            raise HTTPException(status_code=404, detail="Unknown customer")
        return {"customer": customer, "balance": db.balance(customer_id), "entries": db.entries_for(customer_id)}

    @app.get("/api/pending")
    def pending() -> dict[str, Any]:
        return {"entries": db.list_pending()}

    @app.post("/api/entries/{entry_id}/confirm")
    def confirm(entry_id: str) -> dict[str, Any]:
        """The human-in-the-loop step for large entries. Rules are re-checked at confirm time,
        because other entries may have changed the balance since this one was written."""
        entry = db.get_entry(entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Unknown entry")
        if entry["status"] != "pending":
            raise HTTPException(status_code=409, detail=f"Entry is already {entry['status']}")
        balance = db.balance(entry["customer_id"])
        if balance + entry["delta"] < 0:
            raise HTTPException(
                status_code=409,
                detail=f"Confirming would make the balance {rupees(balance + entry['delta'])}. Reject it instead.",
            )
        if not db.set_pending_status(entry_id, "confirmed"):
            raise HTTPException(status_code=409, detail="Entry is no longer pending")
        return {"entry_id": entry_id, "status": "confirmed", "balance": db.balance(entry["customer_id"])}

    @app.post("/api/entries/{entry_id}/reject")
    def reject(entry_id: str) -> dict[str, Any]:
        entry = db.get_entry(entry_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Unknown entry")
        if not db.set_pending_status(entry_id, "rejected"):
            raise HTTPException(status_code=409, detail=f"Entry is already {entry['status']}")
        return {"entry_id": entry_id, "status": "rejected", "balance": db.balance(entry["customer_id"])}

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app
