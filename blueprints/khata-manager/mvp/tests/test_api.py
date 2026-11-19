import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.fakes import FakeClient, message, text, tool_use


@pytest.fixture
def make_client(settings):
    def _make(responses: list) -> TestClient:
        return TestClient(create_app(settings, client=FakeClient(responses)))

    return _make


def big_credit(customer_id: str = "C-003", amount: int = 15000) -> list:
    return [
        message([tool_use("t1", "record_entry", {"customer_id": customer_id, "kind": "credit", "amount": amount,
                                                 "note": "", "allow_duplicate": False})], "tool_use"),
        message([text("Tasdeeq ka intezar hai.")]),
    ]


def test_health(make_client) -> None:
    body = make_client([]).get("/health").json()
    assert body == {"status": "ok", "model": "claude-opus-5-5", "customers": 5}


def test_page_is_served(make_client) -> None:
    response = make_client([]).get("/")
    assert response.status_code == 200 and "Khata" in response.text


def test_chat_starts_and_continues_a_conversation(make_client) -> None:
    client = make_client([message([text("Ji?")]), message([text("Ji, batayein.")])])
    first = client.post("/api/chat", json={"message": "salam"}).json()
    second = client.post("/api/chat", json={"conversation_id": first["conversation_id"], "message": "hisaab"})
    assert second.status_code == 200
    assert second.json()["reply"] == "Ji, batayein."


def test_unknown_conversation(make_client) -> None:
    response = make_client([]).post("/api/chat", json={"conversation_id": "conv_nope", "message": "hi"})
    assert response.status_code == 404


@pytest.mark.parametrize("message_text", ["", "x" * 2001])
def test_message_length_is_validated(make_client, message_text) -> None:
    assert make_client([]).post("/api/chat", json={"message": message_text}).status_code == 422


def test_customers_and_entries(make_client) -> None:
    client = make_client([])
    body = client.get("/api/customers").json()
    assert body["total_owed"] == 7250
    assert body["customers"][0]["id"] == "C-004"

    detail = client.get("/api/customers/C-001/entries").json()
    assert detail["balance"] == 1150 and len(detail["entries"]) == 3
    assert client.get("/api/customers/C-999/entries").status_code == 404


def test_pending_entry_confirm_flow(make_client) -> None:
    client = make_client(big_credit())
    chat = client.post("/api/chat", json={"message": "Sana ko 15000 ka rashan"}).json()
    [entry_id] = chat["pending_entry_ids"]

    assert [e["id"] for e in client.get("/api/pending").json()["entries"]] == [entry_id]
    confirmed = client.post(f"/api/entries/{entry_id}/confirm")
    assert confirmed.json() == {"entry_id": entry_id, "status": "confirmed", "balance": 15000}
    assert client.get("/api/pending").json()["entries"] == []
    # A decision is final.
    assert client.post(f"/api/entries/{entry_id}/confirm").status_code == 409
    assert client.post(f"/api/entries/{entry_id}/reject").status_code == 409


def test_pending_entry_reject_flow(make_client) -> None:
    client = make_client(big_credit())
    entry_id = client.post("/api/chat", json={"message": "Sana ko 15000"}).json()["pending_entry_ids"][0]
    assert client.post(f"/api/entries/{entry_id}/reject").json()["balance"] == 0


def test_confirm_rechecks_the_balance(make_client, settings, db) -> None:
    # Two pending payments that are each fine alone but too much together.
    client = make_client([])
    ids = [
        db.create_entry(customer_id="C-004", kind="payment", amount=3000, delta=-3000, note="", status="pending")
        for _ in range(2)
    ]
    assert client.post(f"/api/entries/{ids[0]}/confirm").status_code == 200
    second = client.post(f"/api/entries/{ids[1]}/confirm")
    assert second.status_code == 409 and "Reject it instead" in second.json()["detail"]


def test_unknown_entry(make_client) -> None:
    client = make_client([])
    assert client.post("/api/entries/E-NOPE00/confirm").status_code == 404
    assert client.post("/api/entries/E-NOPE00/reject").status_code == 404


def test_reminder_in_chat_response(make_client) -> None:
    client = make_client(
        [
            message([tool_use("t1", "prepare_reminder", {"customer_id": "C-004"})], "tool_use"),
            message([text("Reminder tayyar hai.")]),
        ]
    )
    [reminder] = client.post("/api/chat", json={"message": "Bilal ko yaad dila do"}).json()["reminders"]
    assert reminder["customer_name"] == "Bilal Khan"
    assert reminder["whatsapp_url"].startswith("https://wa.me/92399")


def test_rate_limit_becomes_503(make_client) -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.RateLimitError("rate limited", response=httpx2.Response(429, request=request), body=None)
    response = make_client([error]).post("/api/chat", json={"message": "hi"})
    assert response.status_code == 503
