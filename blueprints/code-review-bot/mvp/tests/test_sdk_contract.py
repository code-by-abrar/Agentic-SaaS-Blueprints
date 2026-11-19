"""Contract tests: the REAL Anthropic SDK, with only the network replaced.

The other tests use `FakeClient`, which accepts any keyword argument. These tests
build a real `anthropic.Anthropic` client whose HTTP transport is a local stub that
answers with a server-sent event stream, the way the Claude API answers a streaming
request. So the SDK itself validates our parameters, serializes the exact JSON body
and headers, and assembles the streamed events into the final message we parse.
No API key, no network, no cost.

What this cannot prove: that the live API accepts the request. Run one review
with a real key before relying on it.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.reviewer import REVIEW_SCHEMA, Reviewer, ReviewError
from tests.conftest import sample

BILLING = sample("python-billing")


def sse_body(content: list[dict[str, Any]], stop_reason: str = "end_turn", model: str = "claude-opus-5-5") -> bytes:
    """Encode a final message as the event stream the Claude API sends for `stream: true`."""
    events: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_01",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 2100, "output_tokens": 1},
            },
        }
    ]
    for index, block in enumerate(content):
        if block["type"] == "text":
            events.append({"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}})
            events.append({"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": block["text"]}})
        elif block["type"] == "thinking":
            events.append(
                {"type": "content_block_start", "index": index,
                 "content_block": {"type": "thinking", "thinking": "", "signature": ""}}
            )
            events.append(
                {"type": "content_block_delta", "index": index,
                 "delta": {"type": "signature_delta", "signature": block["signature"]}}
            )
        else:
            events.append({"type": "content_block_start", "index": index, "content_block": block})
        events.append({"type": "content_block_stop", "index": index})
    events.append(
        {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None}, "usage": {"output_tokens": 900}}
    )
    events.append({"type": "message_stop"})
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def review_stream(comments: list[dict[str, Any]], summary: str = "Adds billing.", **kwargs: Any) -> tuple[int, bytes]:
    content = [
        {"type": "thinking", "thinking": "", "signature": "sig-1"},
        {"type": "text", "text": json.dumps({"summary": summary, "comments": comments})},
    ]
    return 200, sse_body(content, **kwargs)


def api_error(status: int, error_type: str) -> tuple[int, bytes]:
    return status, json.dumps({"type": "error", "error": {"type": error_type, "message": "stub"}}).encode()


class StubClaudeAPI:
    """Stands in for api.anthropic.com at the HTTP level and records every request."""

    def __init__(self, responses: list[tuple[int, bytes]]):
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append({"url": str(request.url), "headers": request.headers, "body": json.loads(request.content)})
        if not self.responses:
            raise AssertionError("The reviewer made more API calls than the test scripted")
        status, body = self.responses.pop(0)
        content_type = "text/event-stream" if status == 200 else "application/json"
        return httpx2.Response(status, content=body, headers={"content-type": content_type})

    def client(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(
            api_key="sk-ant-test-key",
            max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self._handle)),
        )


def test_streaming_request_matches_the_claude_api_contract(settings) -> None:
    api = StubClaudeAPI([review_stream([])])
    Reviewer(api.client(), settings).review(BILLING, "Add billing")

    [request] = api.requests
    assert request["url"].startswith("https://api.anthropic.com/v1/messages")
    headers = request["headers"]
    assert "Bearer sk-ant-test-key" in (headers.get("authorization"), f"Bearer {headers.get('x-api-key')}")
    assert headers["anthropic-version"] == anthropic._constants.ANTHROPIC_API_VERSION
    assert "server-side-fallback-2026-07-01" in headers["anthropic-beta"].split(",")

    body = request["body"]
    assert body["stream"] is True
    assert body["model"] == "claude-opus-5-5"
    assert body["max_tokens"] == 64000
    assert body["output_config"] == {"effort": "high", "format": {"type": "json_schema", "schema": REVIEW_SCHEMA}}
    assert body["fallbacks"] == "default"
    assert "betas" not in body
    # Claude Opus 5.5: no thinking config, no sampling params, no forced tool use; no tools at all here.
    for removed in ("thinking", "temperature", "top_p", "top_k", "tool_choice", "tools"):
        assert removed not in body
    [message] = body["messages"]
    assert message["role"] == "user" and message["content"].startswith("Review this pull request.")
    assert "bk_live_7f3a9c21d4e8b6a05f12" not in json.dumps(body)  # the secret never leaves the machine


def test_streamed_reply_is_assembled_and_parsed(settings) -> None:
    api = StubClaudeAPI(
        [review_stream([{"path": "app/users.py", "line": 14, "severity": "high", "category": "security",
                         "title": "SQL injection", "body": "Use a parameter.", "suggestion": "?"}])]
    )
    result = Reviewer(api.client(), settings).review(BILLING)

    assert [(c.line, c.title, c.origin) for c in result.comments] == [
        (5, "Possible secret committed (Hard-coded credential)", "secret_scan"),
        (14, "SQL injection", "model"),
    ]
    assert result.summary == "Adds billing."
    assert result.usage == {"input_tokens": 2100, "output_tokens": 900}


def test_server_side_fallback_reply_is_parsed(settings) -> None:
    content = [
        {"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-4-8"},
         "trigger": {"type": "refusal", "category": None}},
        {"type": "text", "text": json.dumps({"summary": "Fine.", "comments": []})},
    ]
    api = StubClaudeAPI([(200, sse_body(content, model="claude-opus-4-8"))])
    result = Reviewer(api.client(), settings).review(BILLING)
    assert result.summary == "Fine."
    assert result.model == "claude-opus-4-8"


def test_streamed_refusal_raises_a_clear_error(settings) -> None:
    api = StubClaudeAPI([(200, sse_body([], stop_reason="refusal"))])
    with pytest.raises(ReviewError) as info:
        Reviewer(api.client(), settings).review(BILLING)
    assert info.value.code == "refused"


def test_haiku_gets_no_fallback_header_or_param(settings) -> None:
    api = StubClaudeAPI([review_stream([])])
    Reviewer(api.client(), replace(settings, model="claude-haiku-5-5")).review(BILLING)
    [request] = api.requests
    assert "fallbacks" not in request["body"]
    assert "server-side-fallback" not in request["headers"].get("anthropic-beta", "")


@pytest.mark.parametrize(
    ("error", "status", "detail_start"),
    [
        (api_error(401, "authentication_error"), 500, "Claude API key is invalid"),
        (api_error(429, "rate_limit_error"), 503, "Claude is rate limiting"),
        (api_error(529, "overloaded_error"), 502, "Claude API error (529)"),
        (api_error(400, "invalid_request_error"), 502, "Claude API error (400)"),
    ],
)
def test_api_errors_from_the_real_sdk(settings, error, status, detail_start) -> None:
    api = StubClaudeAPI([error])
    response = TestClient(create_app(settings, client=api.client())).post("/api/reviews", json={"diff": BILLING})
    assert response.status_code == status
    assert response.json()["detail"].startswith(detail_start)


def test_full_http_flow_with_the_real_sdk(settings) -> None:
    api = StubClaudeAPI([review_stream([])])
    response = TestClient(create_app(settings, client=api.client())).post(
        "/api/reviews", json={"title": "Add billing", "diff": BILLING}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["verdict"] == "changes_requested"  # the committed secret alone is enough
    assert body["usage"] == {"input_tokens": 2100, "output_tokens": 900}
