"""Contract tests: the REAL Anthropic SDK, with only the network replaced.

The other tests use `FakeClient`, which accepts any keyword argument. These tests
build a real `anthropic.Anthropic` client whose HTTP transport is a local stub, so
the SDK itself validates our parameters, serializes the exact JSON body and
headers that would go to the Claude API, and parses a Claude-shaped streamed
response back into SDK objects. No API key, no network, no cost.

What this cannot prove: that the live API accepts the request, or how good the
notes are. Process one real meeting with your own key before relying on it.
"""

from __future__ import annotations

import json
from typing import Any

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.notes import NOTES_SCHEMA
from app.service import InlineExecutor
from tests.fakes import MEETING_DATE, VTT, FakeTranscriber, good_notes


def sse(content: list[dict[str, Any]], stop_reason: str = "end_turn") -> tuple[int, bytes]:
    """Encode a final message as the event stream the Claude API sends for `stream: true`."""
    events: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {"id": "msg_01", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                        "content": [], "stop_reason": None, "stop_sequence": None,
                        "usage": {"input_tokens": 4200, "output_tokens": 1}},
        }
    ]
    for i, block in enumerate(content):
        if block["type"] == "thinking":
            events.append({"type": "content_block_start", "index": i,
                           "content_block": {"type": "thinking", "thinking": "", "signature": ""}})
            events.append({"type": "content_block_delta", "index": i,
                           "delta": {"type": "signature_delta", "signature": block["signature"]}})
        else:
            events.append({"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}})
            # Structured output arrives as ordinary text deltas; split it to check the SDK joins them.
            text = block["text"]
            middle = len(text) // 2
            for part in (text[:middle], text[middle:]):
                events.append({"type": "content_block_delta", "index": i,
                               "delta": {"type": "text_delta", "text": part}})
        events.append({"type": "content_block_stop", "index": i})
    events.append({"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                   "usage": {"output_tokens": 900}})
    events.append({"type": "message_stop"})
    return 200, "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


NOTES = [{"type": "thinking", "thinking": "", "signature": "sig-n"}, {"type": "text", "text": json.dumps(good_notes())}]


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
        if isinstance(body, bytes):
            return httpx2.Response(status, content=body, headers={"content-type": "text/event-stream"})
        return httpx2.Response(status, json=body)

    def client(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(
            api_key="sk-ant-test-key",
            max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self._handle)),
        )


@pytest.fixture
def run_meeting(settings):
    def _run(responses: list[tuple[int, Any]]) -> tuple[dict[str, Any], StubClaudeAPI]:
        api = StubClaudeAPI(responses)
        app = create_app(settings, client=api.client(), transcriber=FakeTranscriber(), executor=InlineExecutor())
        client = TestClient(app)
        response = client.post(
            "/api/meetings",
            data={"consent": "true", "meeting_date": MEETING_DATE, "title": "Weekly sync"},
            files={"file": ("sync.vtt", VTT.encode())},
        )
        assert response.status_code == 202, response.text
        return response.json(), api

    return _run


def test_full_meeting_through_the_real_sdk(run_meeting) -> None:
    meeting, api = run_meeting([sse(NOTES)])
    assert meeting["status"] == "review", meeting["error"]
    assert meeting["notes"]["title"] == "Product sync"
    [action] = meeting["action_items"]
    assert (action["owner"], action["due_date"], action["quote_checked"]) == ("Bilal Raza", "2026-11-26", True)
    assert meeting["usage"]["input_tokens"] == 4200 and meeting["usage"]["output_tokens"] == 900
    assert len(api.requests) == 1


def test_notes_request_matches_the_claude_api_contract(run_meeting) -> None:
    _, api = run_meeting([sse(NOTES)])
    [request] = api.requests
    assert request["url"].startswith("https://api.anthropic.com/v1/messages")
    assert request["headers"]["anthropic-version"] == anthropic._constants.ANTHROPIC_API_VERSION
    assert "server-side-fallback-2026-07-01" in request["headers"]["anthropic-beta"].split(",")
    body = request["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["stream"] is True
    assert body["max_tokens"] == 32000
    assert body["output_config"] == {"effort": "medium", "format": {"type": "json_schema", "schema": NOTES_SCHEMA}}
    assert body["fallbacks"] == "default"
    assert "betas" not in body  # the SDK moves betas into the anthropic-beta header
    for removed in ("thinking", "temperature", "top_p", "top_k", "tool_choice", "tools"):
        assert removed not in body
    assert isinstance(body["system"], str)
    [user] = body["messages"]
    assert user["role"] == "user" and user["content"].startswith("<transcript>\n[S1 00:00:01] Ayesha Khan:")


def test_refusal_from_the_real_sdk_fails_the_meeting(run_meeting) -> None:
    meeting, _ = run_meeting([sse([], stop_reason="refusal")])
    assert meeting["status"] == "failed"
    assert meeting["error"] == "Claude declined to write notes for this transcript."


@pytest.mark.parametrize(
    ("status", "error_type", "message"),
    [
        (401, "authentication_error", "Claude API key is invalid. Check ANTHROPIC_API_KEY."),
        (429, "rate_limit_error", "The Claude API is rate limiting us. Please try again in a minute."),
        (529, "overloaded_error", "Claude API error (529). Please try again."),
    ],
)
def test_api_errors_from_the_real_sdk_become_clear_messages(run_meeting, status, error_type, message) -> None:
    meeting, _ = run_meeting([(status, {"type": "error", "error": {"type": error_type, "message": "stub"}})])
    assert meeting["status"] == "failed"
    assert meeting["error"] == message
