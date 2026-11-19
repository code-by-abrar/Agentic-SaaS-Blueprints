"""Contract tests: the REAL Anthropic SDK, with only the network replaced.

The other tests use `FakeClient`, which accepts any keyword argument. These tests
build a real `anthropic.Anthropic` client whose HTTP transport is a local stub, so
the SDK itself validates our parameters, serializes the exact JSON body and
headers that would go to the Claude API, and parses Claude-shaped responses
(server tool blocks, pause_turn, streamed citations) back into SDK objects.
No API key, no network, no cost.

What this cannot prove: that the live API accepts the request, or how Claude
really searches. Run one research job with a real key before relying on it.
"""

from __future__ import annotations

import json
from typing import Any

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.planner import PLAN_SCHEMA
from app.research import InlineExecutor
from tests.conftest import TODAY

URL = "https://energy.example.gov/solar-2025"
PAGE = "Solar Statistics 2025. Rooftop solar installations grew by 40 percent in 2025. Costs fell again."
QUOTE = "Rooftop solar installations grew by 40 percent in 2025."
USAGE = {"input_tokens": 1200, "output_tokens": 80, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}


def wire_message(content: list[dict[str, Any]], stop_reason: str = "end_turn", **extra: Any) -> tuple[int, dict]:
    """A response body in the Claude API's JSON wire format."""
    return 200, {
        "id": "msg_01",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {**USAGE, **extra.pop("usage", {})},
        **extra,
    }


def sse(content: list[dict[str, Any]], stop_reason: str = "end_turn") -> tuple[int, bytes]:
    """Encode a final message as the event stream the Claude API sends for `stream: true`."""
    events: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {"id": "msg_02", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                        "content": [], "stop_reason": None, "stop_sequence": None,
                        "usage": {"input_tokens": 3000, "output_tokens": 1}},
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
            events.append({"type": "content_block_delta", "index": i,
                           "delta": {"type": "text_delta", "text": block["text"]}})
            for citation in block.get("citations") or []:
                events.append({"type": "content_block_delta", "index": i,
                               "delta": {"type": "citations_delta", "citation": citation}})
        events.append({"type": "content_block_stop", "index": i})
    events.append({"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                   "usage": {"output_tokens": 900}})
    events.append({"type": "message_stop"})
    return 200, "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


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


PLAN = wire_message([
    {"type": "thinking", "thinking": "", "signature": "sig-plan"},
    {"type": "text", "text": json.dumps({"title": "Solar growth", "assumptions": "",
                                         "sub_questions": [{"question": "How fast did rooftop solar grow?",
                                                            "why": "The core number"}]})},
])

# The worker's first response pauses in the middle of its server-side tool loop.
PAUSED = [
    {"type": "thinking", "thinking": "", "signature": "sig-w1"},
    {"type": "server_tool_use", "id": "srvtoolu_01", "name": "web_search", "input": {"query": "rooftop solar 2025"}},
    {"type": "web_search_tool_result", "tool_use_id": "srvtoolu_01", "content": [
        {"type": "web_search_result", "url": URL, "title": "Solar Statistics 2025",
         "encrypted_content": "EqgfCioIARgBIiQ3YTA", "page_age": "3 weeks ago"}]},
    {"type": "server_tool_use", "id": "srvtoolu_02", "name": "web_fetch", "input": {"url": URL}},
]
RESUMED = [
    {"type": "web_fetch_tool_result", "tool_use_id": "srvtoolu_02", "content": {
        "type": "web_fetch_result", "url": URL, "retrieved_at": "2026-11-18T10:00:00Z",
        "content": {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": PAGE},
                    "title": "Solar Statistics 2025"}}},
    {"type": "tool_use", "id": "toolu_03", "name": "submit_findings", "input": {
        "findings": [{"claim": "Rooftop solar grew 40% in 2025.", "url": URL, "quote": QUOTE}],
        "summary": "It grew 40%.", "gaps": ""}},
]
REPORT = [
    {"type": "thinking", "thinking": "", "signature": "sig-r"},
    {"type": "text", "text": "# Solar growth\n\n"},
    {"type": "text", "text": "Rooftop solar installations grew by 40 percent in 2025.", "citations": [
        {"type": "search_result_location", "source": URL, "title": "Solar Statistics 2025", "cited_text": QUOTE,
         "search_result_index": 0, "start_block_index": 0, "end_block_index": 1}]},
]


def user_side_citations(messages: list[dict[str, Any]]) -> list[Any]:
    """Every non-empty `citations` list on a text block inside a user message (the API rejects these)."""
    found: list[Any] = []

    def walk(blocks: Any) -> None:
        if not isinstance(blocks, list):
            return
        for block in blocks:
            if isinstance(block, dict):
                if block.get("type") == "text" and block.get("citations"):
                    found.append(block["citations"])
                walk(block.get("content"))

    for message in messages:
        if message["role"] == "user":
            walk(message["content"])
    return found


@pytest.fixture
def run_job(settings):
    def _run(responses: list[tuple[int, Any]]) -> tuple[dict[str, Any], StubClaudeAPI]:
        api = StubClaudeAPI(responses)
        client = TestClient(create_app(settings, client=api.client(), executor=InlineExecutor(), today=lambda: TODAY))
        job_id = client.post("/api/research", json={"question": "How fast is rooftop solar growing?"}).json()["id"]
        client.post(f"/api/research/{job_id}/start", json={})
        return client.get(f"/api/research/{job_id}").json(), api

    return _run


def test_full_job_through_the_real_sdk(run_job) -> None:
    job, api = run_job([
        PLAN,
        wire_message(PAUSED, "pause_turn", usage={"server_tool_use": {"web_search_requests": 1, "web_fetch_requests": 0}}),
        wire_message(RESUMED, "tool_use", usage={"server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 1}}),
        sse(REPORT),
    ])

    assert job["status"] == "done", job["error"]
    assert job["report"]["markdown"] == "# Solar growth\n\nRooftop solar installations grew by 40 percent in 2025.[1]"
    assert job["sources"] == [{"number": 1, "url": URL, "title": "Solar Statistics 2025", "findings": [
        {"claim": "Rooftop solar grew 40% in 2025.", "quote": QUOTE, "quote_checked": True, "task_position": 0}]}]
    assert job["usage"]["web_search_requests"] == 1 and job["usage"]["web_fetch_requests"] == 1
    assert len(api.requests) == 4


def test_planner_request_matches_the_claude_api_contract(run_job) -> None:
    _, api = run_job([PLAN, wire_message(RESUMED, "tool_use"), sse(REPORT)])
    first = api.requests[0]
    assert first["url"].startswith("https://api.anthropic.com/v1/messages")
    assert first["headers"]["anthropic-version"] == anthropic._constants.ANTHROPIC_API_VERSION
    assert "server-side-fallback-2026-07-01" in first["headers"]["anthropic-beta"].split(",")
    body = first["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["output_config"] == {"effort": "medium", "format": {"type": "json_schema", "schema": PLAN_SCHEMA}}
    assert body["fallbacks"] == "default"
    assert "betas" not in body  # the SDK moves betas into the anthropic-beta header
    for removed in ("thinking", "temperature", "top_p", "top_k", "tool_choice"):
        assert removed not in body


def test_worker_request_declares_server_tools_and_resumes_pause_turn_unchanged(run_job) -> None:
    _, api = run_job([PLAN, wire_message(PAUSED, "pause_turn"), wire_message(RESUMED, "tool_use"), sse(REPORT)])

    worker = api.requests[1]["body"]
    assert worker["tools"][0] == {"type": "web_search_20260209", "name": "web_search", "max_uses": 5}
    assert worker["tools"][1] == {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": 5,
                                  "max_content_tokens": 15000}
    assert worker["tools"][2]["name"] == "submit_findings" and worker["tools"][2]["strict"] is True
    assert "eager_input_streaming" not in worker["tools"][2]  # not streamed, so not needed
    assert worker["cache_control"] == {"type": "ephemeral"}
    assert "tool_choice" not in worker  # forced tool use isn't allowed on this model

    resumed = api.requests[2]["body"]["messages"]
    # The paused turn goes back byte for byte (encrypted search content included),
    # and no "continue" message is added: the server picks up where it stopped.
    assert resumed[1] == {"role": "assistant", "content": PAUSED}
    assert len(resumed) == 2


def test_writer_gets_search_results_and_streams_citations_back(run_job) -> None:
    job, api = run_job([PLAN, wire_message(RESUMED, "tool_use"), sse(REPORT)])

    writer = api.requests[-1]
    assert writer["body"]["stream"] is True
    assert writer["body"]["max_tokens"] == 64000
    [result] = [b for b in writer["body"]["messages"][0]["content"] if b["type"] == "search_result"]
    assert result == {"type": "search_result", "source": URL, "title": "Solar Statistics 2025",
                      "content": [{"type": "text", "text": QUOTE}], "citations": {"enabled": True}}
    assert user_side_citations(writer["body"]["messages"]) == []
    assert job["report"]["citations"] == [
        {"number": 1, "url": URL, "title": "Solar Statistics 2025", "cited_text": QUOTE}
    ]


def test_fetch_errors_and_search_errors_parse_and_count(run_job) -> None:
    turn = [
        {"type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search", "input": {"query": "solar"}},
        {"type": "web_search_tool_result", "tool_use_id": "srvtoolu_1",
         "content": {"type": "web_search_tool_result_error", "error_code": "too_many_requests"}},
        {"type": "server_tool_use", "id": "srvtoolu_2", "name": "web_fetch", "input": {"url": URL}},
        {"type": "web_fetch_tool_result", "tool_use_id": "srvtoolu_2",
         "content": {"type": "web_fetch_tool_result_error", "error_code": "url_not_accessible"}},
        {"type": "tool_use", "id": "toolu_3", "name": "submit_findings",
         "input": {"findings": [{"claim": "c", "url": URL, "quote": QUOTE}], "summary": "", "gaps": "Blocked."}},
    ]
    job, _ = run_job([PLAN, wire_message(turn, "tool_use")])

    # The page never loaded, so its quote can't count as evidence: no report.
    assert job["status"] == "failed"
    stats = job["tasks"][0]["stats"]
    assert stats["search_errors"] == 1 and stats["fetch_errors"] == 1
    assert stats["dropped"]["not_fetched"] == 1


@pytest.mark.parametrize(
    ("status", "error_type", "http_status", "detail_start"),
    [
        (401, "authentication_error", 500, "Claude API key is invalid"),
        (429, "rate_limit_error", 503, "The Claude API is rate limiting us"),
        (529, "overloaded_error", 502, "Claude API error (529)"),
    ],
)
def test_api_errors_from_the_real_sdk_become_clear_http_errors(settings, status, error_type, http_status,
                                                               detail_start) -> None:
    api = StubClaudeAPI([(status, {"type": "error", "error": {"type": error_type, "message": "stub"}})])
    client = TestClient(create_app(settings, client=api.client(), executor=InlineExecutor()))
    response = client.post("/api/research", json={"question": "How fast is rooftop solar growing?"})
    assert response.status_code == http_status
    assert response.json()["detail"].startswith(detail_start)
