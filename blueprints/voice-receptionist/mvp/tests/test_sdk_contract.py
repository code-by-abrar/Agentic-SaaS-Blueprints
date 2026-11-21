"""Contract tests: the REAL Anthropic SDK, with only the network replaced.

The other tests use `FakeClient`, which accepts any keyword argument. These tests
build a real `anthropic.Anthropic` client whose HTTP transport is a local stub, so
the SDK itself validates our parameters, serializes the exact JSON body and
headers that would go to the Claude API, and parses Claude-shaped responses back
into SDK objects. No API key, no network, no cost.

What this cannot prove: that the live API accepts the request, how fast it answers,
or how good the replies sound. Make a few real calls with your own key before
relying on it.
"""

from __future__ import annotations

import json
from typing import Any

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.fakes import TOMORROW, FakeSTT, hold_args


def api_message(content: list[dict[str, Any]], stop_reason: str = "end_turn") -> tuple[int, dict[str, Any]]:
    return 200, {
        "id": "msg_01", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": content, "stop_reason": stop_reason, "stop_sequence": None,
        "usage": {"input_tokens": 900, "output_tokens": 80, "cache_read_input_tokens": 2600,
                  "cache_creation_input_tokens": 300},
    }


def think(sig: str) -> dict[str, Any]:
    return {"type": "thinking", "thinking": "", "signature": sig}


class StubClaudeAPI:
    """Stands in for api.anthropic.com at the HTTP level and records every request."""

    def __init__(self, responses: list[tuple[int, Any]]):
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append({"url": str(request.url), "headers": request.headers, "body": json.loads(request.content)})
        if not self.responses:
            raise AssertionError("The code made more API calls than the test scripted")
        status, body = self.responses.pop(0)
        return httpx2.Response(status, json=body)

    def client(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(
            api_key="sk-ant-test-key",
            max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self._handle)),
        )


@pytest.fixture
def phone(settings, clock):
    """phone(responses) -> (TestClient, stub, call_id): a started call wired to the stub API."""

    def _make(responses):
        stub = StubClaudeAPI(responses)
        app = create_app(settings, client=stub.client(), stt=FakeSTT(), clock=clock)
        client = TestClient(app)
        call = client.post("/api/calls", json={"language": "en"}).json()
        return client, stub, call["id"]

    return _make


def turn(client: TestClient, call_id: str, text: str) -> dict[str, Any]:
    response = client.post(f"/api/calls/{call_id}/turns", data={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def test_tool_loop_through_the_real_sdk(phone) -> None:
    find = {"type": "tool_use", "id": "toolu_1", "name": "find_slots",
            "input": {"service_id": "oil_change", "date": TOMORROW, "earliest_time": ""}}
    client, stub, call_id = phone([
        api_message([think("sig-a"), find], "tool_use"),
        api_message([think("sig-b"), {"type": "text", "text": "Tomorrow I have 9, 9:30 or 10."}]),
    ])
    body = turn(client, call_id, "Oil change tomorrow?")
    assert body["last_turn"]["reply_text"] == "Tomorrow I have 9, 9:30 or 10."
    assert body["usage"]["model_calls"] == 2 and body["usage"]["cache_read_input_tokens"] == 5200

    first, second = (r["body"] for r in stub.requests)
    request = stub.requests[0]
    assert request["url"].startswith("https://api.anthropic.com/v1/messages")
    assert request["headers"]["anthropic-version"] == anthropic._constants.ANTHROPIC_API_VERSION
    assert "server-side-fallback-2026-07-01" in request["headers"]["anthropic-beta"].split(",")
    assert first["model"] == "claude-opus-5-5" and first["fallbacks"] == "default"
    assert first["output_config"] == {"effort": "low"}
    assert first["cache_control"] == {"type": "ephemeral"}
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert all(t["strict"] is True for t in first["tools"])
    assert "betas" not in first  # sent as a header, not in the body
    # The second request replays the thinking block and the tool call unchanged.
    assert second["messages"][1]["content"] == [think("sig-a"), find]
    result = second["messages"][2]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_1"
    assert json.loads(result["content"])["day"] == "Tuesday 24 November"


def test_system_note_is_serialized_as_a_system_message(phone) -> None:
    client, stub, call_id = phone([
        api_message([think("sig-a"), {"type": "text", "text": "Special price Rs 5,000."}]),
        api_message([think("sig-b"), {"type": "text", "text": "A general service is Rs 6,500."}]),
    ])
    body = turn(client, call_id, "Discount?")
    assert body["last_turn"]["flags"] == ["unknown_price"]
    retry = stub.requests[1]["body"]["messages"]
    assert [m["role"] for m in retry] == ["user", "system"]
    assert "Rs 5,000" in retry[1]["content"]


def test_booking_flow_and_error_mapping(phone) -> None:
    hold = {"type": "tool_use", "id": "toolu_h", "name": "hold_slot", "input": hold_args("10:00")}
    client, stub, call_id = phone([
        api_message([think("s1"), hold], "tool_use"),
        api_message([think("s2"), {"type": "text", "text": "Shall I confirm Tuesday at 10:00?"}]),
        (529, {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}),
    ])
    body = turn(client, call_id, "Book oil change tomorrow 10, Ali Raza, 0300 1234567, Honda City")
    assert body["hold"]["start"] == "10:00"
    body = turn(client, call_id, "Yes")
    assert body["warning"] == "Claude API error (529). Please try again."
    assert body["last_turn"]["flags"] == ["api_error"] and body["bookings"] == []
