import json
from datetime import timedelta

import pytest

from app.db import Database, utcnow
from app.tools import TOOL_DEFINITIONS, ToolExecutor, evaluate_refund


@pytest.fixture
def executor(db, kb, settings) -> ToolExecutor:
    conversation_id = db.create_conversation()
    return ToolExecutor(db, kb, settings, conversation_id)


# ---------- tool schemas ----------


def test_every_tool_schema_is_strict() -> None:
    for tool in TOOL_DEFINITIONS:
        schema = tool["input_schema"]
        assert tool["strict"] is True
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"]), tool["name"]


# ---------- refund policy (pure function) ----------


def _order(**overrides):
    now = utcnow()
    order = {
        "id": "ACM-1",
        "status": "delivered",
        "total": 20.0,
        "delivered_at": (now - timedelta(days=3)).isoformat(),
    }
    order.update(overrides)
    return order


def _decide(order, existing=()):
    return evaluate_refund(order, list(existing), now=utcnow(), auto_approve_limit=50.0, window_days=30)


def test_small_refund_inside_window_is_approved() -> None:
    assert _decide(_order()).kind == "approved"


def test_refund_exactly_at_limit_is_approved() -> None:
    assert _decide(_order(total=50.0)).kind == "approved"


def test_refund_over_limit_needs_human_review() -> None:
    assert _decide(_order(total=50.01)).kind == "pending_review"


def test_refund_outside_window_is_rejected() -> None:
    old = (utcnow() - timedelta(days=31)).isoformat()
    decision = _decide(_order(delivered_at=old))
    assert decision.kind == "rejected"
    assert "30 days" in decision.message


@pytest.mark.parametrize("status", ["processing", "shipped"])
def test_refund_before_delivery_is_rejected(status: str) -> None:
    assert _decide(_order(status=status, delivered_at=None)).kind == "rejected"


def test_cancelled_order_is_rejected() -> None:
    assert "refunded automatically" in _decide(_order(status="cancelled")).message


def test_second_refund_is_rejected() -> None:
    decision = _decide(_order(), existing=[{"status": "approved"}])
    assert decision.kind == "rejected"
    assert "already exists" in decision.message


# ---------- tool execution ----------


def test_order_lookup_needs_matching_email(executor: ToolExecutor) -> None:
    found = executor.run("get_order_status", {"order_id": "acm-10002", "email": " Sara@Example.com "})
    data = json.loads(found.content)
    assert data["status"] == "shipped"
    assert data["tracking_number"] == "FS123456789"
    assert "email" not in data  # never echo personal data back

    wrong_email = executor.run("get_order_status", {"order_id": "ACM-10002", "email": "other@example.com"})
    missing = executor.run("get_order_status", {"order_id": "ACM-99999", "email": "sara@example.com"})
    # Same answer for both, so the tool can't be used to discover other people's orders.
    assert wrong_email.content == missing.content
    assert not wrong_email.is_error


def test_malformed_order_id_is_a_tool_error(executor: ToolExecutor) -> None:
    outcome = executor.run("get_order_status", {"order_id": "12345", "email": "sara@example.com"})
    assert outcome.is_error
    assert "ACM-10234" in outcome.content


def test_small_refund_is_approved_once(executor: ToolExecutor, db: Database) -> None:
    first = executor.run("request_refund", {"order_id": "ACM-10003", "email": "bilal@example.com", "reason": "Wrong size"})
    assert "approved" in first.content
    assert "5-7 business days" in first.content
    second = executor.run("request_refund", {"order_id": "ACM-10003", "email": "bilal@example.com", "reason": "Again"})
    assert "already exists" in second.content
    assert [r["status"] for r in db.refunds_for_order("ACM-10003")] == ["approved"]
    assert executor.created_ticket_ids == []


def test_large_refund_creates_ticket(executor: ToolExecutor, db: Database) -> None:
    outcome = executor.run("request_refund", {"order_id": "ACM-10004", "email": "omar@example.com", "reason": "Faulty"})
    assert len(executor.created_ticket_ids) == 1
    ticket_id = executor.created_ticket_ids[0]
    assert ticket_id in outcome.content
    ticket = next(t for t in db.list_tickets() if t["id"] == ticket_id)
    assert ticket["category"] == "refund"
    assert ticket["customer_email"] == "omar@example.com"
    assert db.refunds_for_order("ACM-10004")[0]["status"] == "pending_review"


def test_old_order_refund_is_rejected(executor: ToolExecutor) -> None:
    outcome = executor.run("request_refund", {"order_id": "ACM-10005", "email": "hina@example.com", "reason": "Broke"})
    assert "outside the return window" in outcome.content


def test_create_ticket_requires_email(executor: ToolExecutor) -> None:
    fields = {"summary": "Parcel damaged", "category": "damaged_item", "priority": "high", "reason_for_escalation": "x"}
    assert executor.run("create_ticket", {**fields, "customer_email": ""}).is_error
    assert executor.run("create_ticket", {**fields, "customer_email": "not-an-email"}).is_error
    ok = executor.run("create_ticket", {**fields, "customer_email": "ali@example.com"})
    assert not ok.is_error
    assert len(executor.created_ticket_ids) == 1


def test_search_tool_returns_citable_results(executor: ToolExecutor) -> None:
    outcome = executor.run("search_knowledge_base", {"query": "return window"})
    assert isinstance(outcome.content, list)
    assert outcome.content[0]["type"] == "search_result"
    empty = executor.run("search_knowledge_base", {"query": "xyzzy"})
    assert empty.content == "No help center article matches this query."


def test_unknown_tool_and_bad_arguments_are_errors(executor: ToolExecutor) -> None:
    assert executor.run("delete_everything", {}).is_error
    assert executor.run("get_order_status", {"order_id": "ACM-10002"}).is_error  # missing email
