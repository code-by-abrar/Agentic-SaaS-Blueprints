"""Tools the support agent can call, and the code that runs them.

Design rule: business policy lives in code, not in the prompt. The model decides
*when* to ask for a refund; `evaluate_refund` decides *whether* it is allowed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from .config import Settings
from .db import Database, utcnow
from .kb import KnowledgeBase

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ORDER_ID_RE = re.compile(r"^[A-Z]{2,5}-\d{3,10}$")

TICKET_CATEGORIES = ["refund", "damaged_item", "billing", "account", "shipping", "other"]
TICKET_PRIORITIES = ["low", "normal", "high", "urgent"]

# `strict: True` makes the API guarantee that every tool input matches its schema.
TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "search_knowledge_base",
        "description": (
            "Search the help center articles (shipping, returns, refunds, payments, accounts, warranty). "
            "Call this before answering any question about policies or how something works."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Short search query in English, e.g. 'return window'"}
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_order_status",
        "description": (
            "Look up one order. Requires the order ID and the email address used for the order; "
            "both must match or no order is returned."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "Order ID such as ACM-10234"},
                "email": {"type": "string", "description": "Email address the customer used for the order"},
            },
            "required": ["order_id", "email"],
            "additionalProperties": False,
        },
    },
    {
        "name": "request_refund",
        "description": (
            "Request a refund for a delivered order. The refund policy is applied automatically and the "
            "result says whether it was approved, sent to a human for review, or rejected and why."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string"},
                "email": {"type": "string", "description": "Email address used for the order"},
                "reason": {"type": "string", "description": "The customer's reason, in one sentence"},
            },
            "required": ["order_id", "email", "reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": "create_ticket",
        "description": (
            "Hand the conversation to a human agent. Use when the customer asks for a human, reports a "
            "damaged item or billing problem, stays unhappy after you tried to help, or needs something "
            "your other tools cannot do."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "summary": {"type": "string", "description": "One or two sentences a human agent can act on"},
                "category": {"type": "string", "enum": TICKET_CATEGORIES},
                "priority": {"type": "string", "enum": TICKET_PRIORITIES},
                "customer_email": {
                    "type": "string",
                    "description": "Customer email address. If you don't have it, ask the customer first.",
                },
                "reason_for_escalation": {"type": "string"},
            },
            "required": ["summary", "category", "priority", "customer_email", "reason_for_escalation"],
            "additionalProperties": False,
        },
    },
]


@dataclass(frozen=True)
class ToolOutcome:
    content: str | list[dict[str, Any]]
    is_error: bool = False


@dataclass(frozen=True)
class RefundDecision:
    kind: Literal["approved", "pending_review", "rejected"]
    message: str


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value)


def evaluate_refund(
    order: dict[str, Any],
    existing_refunds: list[dict[str, Any]],
    *,
    now: datetime,
    auto_approve_limit: float,
    window_days: int,
) -> RefundDecision:
    """The refund policy. Pure function: easy to read, test and change."""
    if existing_refunds:
        status = existing_refunds[0]["status"]
        return RefundDecision("rejected", f"A refund for this order already exists (status: {status}).")
    if order["status"] == "cancelled":
        return RefundDecision("rejected", "This order was cancelled. Cancelled orders are refunded automatically.")
    if order["status"] != "delivered" or not order.get("delivered_at"):
        return RefundDecision(
            "rejected",
            f"This order is '{order['status']}', not delivered yet. Refunds are possible after delivery.",
        )
    if now - _parse_iso(order["delivered_at"]) > timedelta(days=window_days):
        return RefundDecision(
            "rejected", f"This order was delivered more than {window_days} days ago, outside the return window."
        )
    if order["total"] <= auto_approve_limit:
        return RefundDecision("approved", "Refund approved.")
    return RefundDecision("pending_review", "Refund needs review by a human agent.")


@dataclass
class ToolExecutor:
    """Runs tool calls for one conversation and remembers the tickets it created."""

    db: Database
    kb: KnowledgeBase
    settings: Settings
    conversation_id: str
    now: datetime = field(default_factory=utcnow)
    created_ticket_ids: list[str] = field(default_factory=list)

    def run(self, name: str, tool_input: dict[str, Any]) -> ToolOutcome:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return ToolOutcome(f"Unknown tool: {name}", is_error=True)
        try:
            return handler(**tool_input)
        except (TypeError, ValueError) as exc:
            # Bad input: tell the model what went wrong so it can retry or ask the customer.
            return ToolOutcome(f"Invalid input for {name}: {exc}", is_error=True)

    # ---------- helpers ----------

    def _verified_order(self, order_id: str, email: str) -> dict[str, Any] | None:
        """Return the order only when the email matches. Same answer for 'wrong email'
        and 'no such order', so the tool cannot be used to discover other people's orders."""
        order_id = order_id.strip().upper()
        if not _ORDER_ID_RE.match(order_id):
            raise ValueError("order_id should look like ACM-10234")
        order = self.db.get_order(order_id)
        if order is None or order["email"] != email.strip().lower():
            return None
        return order

    def _ticket(self, **fields: Any) -> str:
        ticket_id = self.db.create_ticket(conversation_id=self.conversation_id, **fields)
        self.created_ticket_ids.append(ticket_id)
        return ticket_id

    # ---------- tools ----------

    def _tool_search_knowledge_base(self, query: str) -> ToolOutcome:
        results = self.kb.search(query, k=3)
        if not results:
            return ToolOutcome("No help center article matches this query.")
        return ToolOutcome([chunk.to_search_result() for chunk, _score in results])

    def _tool_get_order_status(self, order_id: str, email: str) -> ToolOutcome:
        order = self._verified_order(order_id, email)
        if order is None:
            return ToolOutcome("No order found with that order ID and email address.")
        refunds = self.db.refunds_for_order(order["id"])
        public = {k: v for k, v in order.items() if k != "email"}
        public["refund"] = (
            {"status": refunds[0]["status"], "amount": refunds[0]["amount"]} if refunds else None
        )
        return ToolOutcome(json.dumps(public))

    def _tool_request_refund(self, order_id: str, email: str, reason: str) -> ToolOutcome:
        order = self._verified_order(order_id, email)
        if order is None:
            return ToolOutcome("No order found with that order ID and email address.")
        decision = evaluate_refund(
            order,
            self.db.refunds_for_order(order["id"]),
            now=self.now,
            auto_approve_limit=self.settings.refund_auto_approve_limit,
            window_days=self.settings.refund_window_days,
        )
        amount = f"{order['total']:.2f} {order['currency']}"
        if decision.kind == "approved":
            self.db.create_refund(order_id=order["id"], amount=order["total"], status="approved", ticket_id=None)
            return ToolOutcome(
                f"Refund of {amount} approved for {order['id']}. "
                "It reaches the original payment method in 5-7 business days."
            )
        if decision.kind == "pending_review":
            ticket_id = self._ticket(
                category="refund",
                priority="normal",
                summary=f"Refund review for {order['id']} ({amount}). Customer reason: {reason}",
                customer_email=order["email"],
                reason=f"Refund above the {self.settings.refund_auto_approve_limit:.2f} auto-approve limit",
            )
            self.db.create_refund(
                order_id=order["id"], amount=order["total"], status="pending_review", ticket_id=ticket_id
            )
            return ToolOutcome(
                f"Refund of {amount} for {order['id']} sent to a human agent for review (ticket {ticket_id}). "
                "The customer gets an answer by email within 1 business day."
            )
        return ToolOutcome(f"Refund not possible for {order['id']}: {decision.message}")

    def _tool_create_ticket(
        self, summary: str, category: str, priority: str, customer_email: str, reason_for_escalation: str
    ) -> ToolOutcome:
        if category not in TICKET_CATEGORIES:
            raise ValueError(f"category must be one of {TICKET_CATEGORIES}")
        if priority not in TICKET_PRIORITIES:
            raise ValueError(f"priority must be one of {TICKET_PRIORITIES}")
        email = customer_email.strip().lower()
        if not email:
            raise ValueError("customer_email is empty. Ask the customer for their email address first")
        if not _EMAIL_RE.match(email):
            raise ValueError("customer_email is not a valid email address")
        if not summary.strip():
            raise ValueError("summary must not be empty")
        ticket_id = self._ticket(
            category=category,
            priority=priority,
            summary=summary.strip(),
            customer_email=email,
            reason=reason_for_escalation.strip() or "not given",
        )
        return ToolOutcome(f"Ticket {ticket_id} created. A human agent will reply to {email} by email.")
