import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.fakes import FakeClient, message, text


@pytest.fixture
def make_client(settings):
    def _make(responses: list) -> TestClient:
        return TestClient(create_app(settings, client=FakeClient(responses)))

    return _make


def test_health(make_client) -> None:
    response = make_client([]).get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["kb_sections"] > 10


def test_chat_starts_and_continues_a_conversation(make_client) -> None:
    client = make_client([message([text("Hello!")]), message([text("Glad to help.")])])
    first = client.post("/api/chat", json={"message": "hi"})
    assert first.status_code == 200
    body = first.json()
    assert body["reply"] == "Hello!"
    assert body["escalated"] is False
    assert body["conversation_id"].startswith("conv_")

    second = client.post("/api/chat", json={"conversation_id": body["conversation_id"], "message": "thanks"})
    assert second.status_code == 200
    assert second.json()["conversation_id"] == body["conversation_id"]


def test_chat_validates_input(make_client) -> None:
    client = make_client([])
    assert client.post("/api/chat", json={"message": ""}).status_code == 422
    assert client.post("/api/chat", json={"message": "x" * 4001}).status_code == 422
    assert client.post("/api/chat", json={"conversation_id": "conv_missing", "message": "hi"}).status_code == 404


def test_rate_limit_becomes_503(make_client) -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.RateLimitError("rate limited", response=httpx.Response(429, request=request), body=None)
    response = make_client([error]).post("/api/chat", json={"message": "hi"})
    assert response.status_code == 503


def test_missing_api_key_gives_a_clear_message(make_client) -> None:
    error = TypeError("Could not resolve authentication method. Expected one of api_key ...")
    response = make_client([error]).post("/api/chat", json={"message": "hi"})
    assert response.status_code == 500
    assert "ANTHROPIC_API_KEY" in response.json()["detail"]


def test_tickets_and_index_page(make_client) -> None:
    client = make_client([])
    assert client.get("/api/tickets").json() == {"tickets": []}
    page = client.get("/")
    assert page.status_code == 200
    assert "Support Agent" in page.text
