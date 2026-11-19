"""Contract tests: the REAL Anthropic SDK, with only the network replaced.

The other tests use `FakeClient`, which accepts any keyword argument. These tests
build a real `anthropic.Anthropic` client whose HTTP transport is a local stub, so
the SDK itself validates our parameters, serializes the exact JSON body and
headers that would go to the Claude API, and parses a Claude-shaped streamed
response back into SDK objects. No API key, no network, no cost.

What this cannot prove: that the live API accepts the request, or how good the
fit scores and proposals are. Analyse a few real job posts with your own key
before relying on it.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from app.analyzer import ANALYSIS_SCHEMA
from app.followups import FOLLOW_UP_SCHEMA
from app.main import create_app
from app.service import InlineExecutor
from tests.conftest import Clock
from tests.fakes import GOOD_POST, PROFILE, good_analysis


def sse(content: list[dict[str, Any]], stop_reason: str = "end_turn", cache_read: int = 0) -> tuple[int, bytes]:
    """Encode a final message as the event stream the Claude API sends for `stream: true`."""
    events: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {"id": "msg_01", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                        "content": [], "stop_reason": None, "stop_sequence": None,
                        "usage": {"input_tokens": 1800, "output_tokens": 1, "cache_read_input_tokens": cache_read,
                                  "cache_creation_input_tokens": 0 if cache_read else 1700}},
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
                   "usage": {"output_tokens": 2600}})
    events.append({"type": "message_stop"})
    return 200, "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def json_reply(body: dict[str, Any], **kwargs: Any) -> tuple[int, bytes]:
    return sse([{"type": "thinking", "thinking": "", "signature": "sig-1"}, {"type": "text", "text": json.dumps(body)}],
               **kwargs)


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
def app_with(settings):
    def _make(responses: list[tuple[int, Any]]) -> tuple[TestClient, StubClaudeAPI, Clock]:
        api = StubClaudeAPI(responses)
        clock = Clock()
        client = TestClient(create_app(settings, client=api.client(), executor=InlineExecutor(), clock=clock))
        assert client.put("/api/profile", json=PROFILE).status_code == 200
        return client, api, clock

    return _make


def analyse(client: TestClient) -> dict[str, Any]:
    response = client.post("/api/jobs", json={"post_text": GOOD_POST, "platform": "Upwork"})
    assert response.status_code == 202, response.text
    return response.json()


def test_full_analysis_through_the_real_sdk(app_with) -> None:
    client, api, _ = app_with([json_reply(good_analysis())])
    job = analyse(client)
    assert job["status"] == "ready", job["error"]
    assert (job["fit_score"], job["fit_label"]) == (95, "strong")
    assert job["usage"]["input_tokens"] == 1800 and job["usage"]["output_tokens"] == 2600
    assert job["usage"]["cache_creation_input_tokens"] == 1700
    assert len(api.requests) == 1


def test_analysis_request_matches_the_claude_api_contract(app_with) -> None:
    client, api, _ = app_with([json_reply(good_analysis())])
    analyse(client)
    [request] = api.requests
    assert request["url"].startswith("https://api.anthropic.com/v1/messages")
    assert request["headers"]["anthropic-version"] == anthropic._constants.ANTHROPIC_API_VERSION
    assert "server-side-fallback-2026-07-01" in request["headers"]["anthropic-beta"].split(",")
    body = request["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["stream"] is True
    assert body["max_tokens"] == 32000
    assert body["output_config"] == {"effort": "medium", "format": {"type": "json_schema", "schema": ANALYSIS_SCHEMA}}
    assert body["fallbacks"] == "default"
    assert "betas" not in body  # the SDK moves betas into the anthropic-beta header
    for removed in ("thinking", "temperature", "top_p", "top_k", "tool_choice", "tools"):
        assert removed not in body
    # Instructions, then the profile with the cache breakpoint.
    instructions, profile = body["system"]
    assert instructions["type"] == "text" and "cache_control" not in instructions
    assert profile["cache_control"] == {"type": "ephemeral"} and profile["text"].startswith("<profile>")
    [user] = body["messages"]
    assert user["role"] == "user" and user["content"].startswith("<job_post>\nReact + Django developer")


def test_follow_up_request_through_the_real_sdk(app_with) -> None:
    client, api, clock = app_with([json_reply(good_analysis()), json_reply({"message": "Hi again!"})])
    job = analyse(client)
    assert client.post(f"/api/jobs/{job['id']}/mark-sent", json={}).status_code == 200
    clock.now = datetime(2026, 11, 23, 6, 0, tzinfo=timezone.utc)
    draft = client.post(f"/api/jobs/{job['id']}/follow-ups/1/draft")
    assert draft.status_code == 200 and draft.json()["draft_text"] == "Hi again!"
    body = api.requests[1]["body"]
    assert body["max_tokens"] == 16000 and body["stream"] is True
    assert body["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": FOLLOW_UP_SCHEMA}}
    assert isinstance(body["system"], str) and "follow-up 1 of 2" in body["system"]


def test_refusal_from_the_real_sdk_fails_the_job(app_with) -> None:
    client, _, _ = app_with([sse([], stop_reason="refusal")])
    job = analyse(client)
    assert job["status"] == "failed"
    assert job["error"] == "Claude declined to analyse this job post."
    assert job["usage"]["model_calls"] == 1


@pytest.mark.parametrize(
    ("status", "error_type", "message"),
    [
        (401, "authentication_error", "Claude API key is invalid. Check ANTHROPIC_API_KEY."),
        (429, "rate_limit_error", "The Claude API is rate limiting us. Please try again in a minute."),
        (529, "overloaded_error", "Claude API error (529). Please try again."),
    ],
)
def test_api_errors_from_the_real_sdk_become_clear_messages(app_with, status, error_type, message) -> None:
    client, _, _ = app_with([(status, {"type": "error", "error": {"type": error_type, "message": "stub"}})])
    job = analyse(client)
    assert job["status"] == "failed"
    assert job["error"] == message


def test_follow_up_api_error_is_an_http_error_not_a_crash(app_with) -> None:
    client, _, clock = app_with([json_reply(good_analysis()),
                                 (429, {"type": "error", "error": {"type": "rate_limit_error", "message": "stub"}})])
    job = analyse(client)
    client.post(f"/api/jobs/{job['id']}/mark-sent", json={})
    clock.now = datetime(2026, 11, 23, 6, 0, tzinfo=timezone.utc)
    response = client.post(f"/api/jobs/{job['id']}/follow-ups/1/draft")
    assert response.status_code == 503 and "rate limiting" in response.json()["detail"]
