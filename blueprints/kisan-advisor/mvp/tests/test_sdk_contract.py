"""Contract tests: the REAL Anthropic SDK, with only the network replaced.

The other tests use `FakeClient`, which accepts any keyword argument. These tests
build a real `anthropic.Anthropic` client whose HTTP transport is a local stub, so
the SDK itself validates our parameters, serializes the exact JSON body and
headers that would go to the Claude API (image blocks included), and parses
Claude-shaped responses back into SDK objects. No API key, no network, no cost.

What this cannot prove: that the live API accepts the request, or how well the
model reads real crop photos. Run the app with a real key and real photos
before relying on it.
"""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from typing import Any

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from app.agent import REFUSAL_TEXT, KisanAgent
from app.main import create_app
from tests.fakes import photo_b64


def wire_message(content: list[dict[str, Any]], stop_reason: str = "end_turn", **extra: Any) -> dict[str, Any]:
    """A response body in the Claude API's JSON wire format."""
    return {
        "id": "msg_01",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": 2600,
            "output_tokens": 90,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 2000,
        },
        **extra,
    }


def api_error(status: int, error_type: str, message: str) -> tuple[int, dict[str, Any]]:
    return status, {"type": "error", "error": {"type": error_type, "message": message}}


class StubClaudeAPI:
    """Stands in for api.anthropic.com at the HTTP level and records every request."""

    def __init__(self, responses: list[tuple[int, dict[str, Any]]]):
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def _handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(
            {"url": str(request.url), "headers": request.headers, "body": json.loads(request.content)}
        )
        if not self.responses:
            raise AssertionError("The agent made more API calls than the test scripted")
        status, body = self.responses.pop(0)
        return httpx2.Response(status, json=body)

    def client(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(
            api_key="sk-ant-test-key",
            max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self._handle)),
        )


@pytest.fixture
def make_real_agent(settings, db, guide):
    def _make(responses: list[tuple[int, dict[str, Any]]], **overrides: Any) -> tuple[KisanAgent, StubClaudeAPI]:
        api = StubClaudeAPI(responses)
        return KisanAgent(api.client(), replace(settings, **overrides), db, guide), api

    return _make


DIAGNOSE_TURN = [
    {"type": "thinking", "thinking": "", "signature": "sig-turn-1"},
    {
        "type": "tool_use",
        "id": "toolu_01",
        "name": "record_diagnosis",
        "input": {
            "crop": "wheat",
            "problem_id": "wheat-yellow-rust",
            "confidence": "high",
            "observed_signs": "Yellow powdery pustules in stripes between veins",
        },
    },
]
ANSWER_TURN = [{"type": "text", "text": "Ye peeli kungi hai. Neeche diye gaye qadam dekhein."}]


def test_first_request_matches_the_claude_api_contract(make_real_agent, db, add_photo) -> None:
    agent, api = make_real_agent([(200, wire_message(DIAGNOSE_TURN, "tool_use")), (200, wire_message(ANSWER_TURN))])
    conversation_id = db.create_conversation()
    photo_id = add_photo(conversation_id)
    agent.reply(conversation_id, "gandum ke patte", [photo_id])

    first = api.requests[0]
    assert first["url"].startswith("https://api.anthropic.com/v1/messages")
    assert first["headers"]["anthropic-version"] == anthropic._constants.ANTHROPIC_API_VERSION
    assert "server-side-fallback-2026-07-01" in first["headers"]["anthropic-beta"].split(",")

    body = first["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["max_tokens"] == 16000
    assert body["output_config"] == {"effort": "high"}
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["fallbacks"] == "default"
    assert "betas" not in body  # the SDK moves betas into the anthropic-beta header
    # Claude Opus 5.5: no thinking config (it can't be disabled), no sampling params, no forced tool use.
    for removed in ("thinking", "temperature", "top_p", "top_k", "tool_choice"):
        assert removed not in body
    assert {t["name"] for t in body["tools"]} == {"get_crop_guide", "record_diagnosis", "request_expert"}
    assert all(t["strict"] is True for t in body["tools"])

    image, words = body["messages"][0]["content"]
    assert image == {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.standard_b64encode(db.get_photo(photo_id)["data"]).decode(),
        },
    }
    assert words == {"type": "text", "text": "gandum ke patte"}


def test_tool_round_trip_and_history_replay_with_the_photo(make_real_agent, db, add_photo) -> None:
    agent, api = make_real_agent(
        [
            (200, wire_message(DIAGNOSE_TURN, "tool_use")),
            (200, wire_message(ANSWER_TURN)),
            (200, wire_message([{"type": "text", "text": "Ji."}])),
        ]
    )
    conversation_id = db.create_conversation()
    reply = agent.reply(conversation_id, "gandum", [add_photo(conversation_id)])
    assert reply.text == ANSWER_TURN[0]["text"]
    assert reply.usage == {"input_tokens": 5200, "output_tokens": 180, "cache_read_input_tokens": 4000}
    assert reply.cards[0]["status"] == "advised"

    second = api.requests[1]["body"]["messages"]
    assert second[1] == {"role": "assistant", "content": DIAGNOSE_TURN}  # thinking signature unchanged
    [result] = second[2]["content"]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_01"
    assert "advice card" in result["content"]

    agent.reply(conversation_id, "shukriya")
    latest = api.requests[2]["body"]["messages"]
    assert latest[: len(second)] == second  # same image bytes, same blocks: the cache prefix holds
    assert latest[len(second)] == {"role": "assistant", "content": ANSWER_TURN}


def test_expert_answer_is_serialized_as_a_system_message(make_real_agent, db, add_photo) -> None:
    low = [dict(DIAGNOSE_TURN[1], input=dict(DIAGNOSE_TURN[1]["input"], confidence="low"))]
    agent, api = make_real_agent(
        [
            (200, wire_message(low, "tool_use")),
            (200, wire_message(ANSWER_TURN)),
            (200, wire_message([{"type": "text", "text": "Expert ne tasdeeq kar di hai."}])),
        ]
    )
    conversation_id = db.create_conversation()
    case_id = agent.reply(conversation_id, "gandum", [add_photo(conversation_id)]).cards[0]["case_id"]
    db.review_case(case_id, "Haan, peeli kungi hai.")
    agent.reply(conversation_id, "expert ne kya kaha?")

    messages = api.requests[2]["body"]["messages"]
    assert messages[-1] == {
        "role": "system",
        "content": f"Answer from the agriculture expert who reviewed case {case_id} "
        "(Peeli kungi (zard zang) (Yellow (stripe) rust)): Haan, peeli kungi hai.",
    }
    assert messages[-2]["role"] == "user"


def test_models_without_server_side_fallbacks_get_no_fallback_params(make_real_agent, db) -> None:
    agent, api = make_real_agent([(200, wire_message([{"type": "text", "text": "Ji"}]))], model="claude-haiku-5-5")
    agent.reply(db.create_conversation(), "salam")
    assert "fallbacks" not in api.requests[0]["body"]
    assert "server-side-fallback-2026-07-01" not in api.requests[0]["headers"].get("anthropic-beta", "")


def test_refusal_is_parsed(make_real_agent, db) -> None:
    refusal = wire_message(
        [], "refusal", stop_details={"type": "refusal", "category": "bio", "explanation": "Declined."}
    )
    agent, _ = make_real_agent([(200, refusal)])
    reply = agent.reply(db.create_conversation(), "something that gets declined")
    assert reply.stop_reason == "refusal" and reply.text == REFUSAL_TEXT


@pytest.mark.parametrize(
    ("error", "status", "detail_start"),
    [
        (api_error(401, "authentication_error", "invalid x-api-key"), 500, "Claude API key is invalid"),
        (api_error(429, "rate_limit_error", "rate limited"), 503, "Abhi rush hai"),
        (api_error(529, "overloaded_error", "Overloaded"), 502, "Claude API error (529)"),
        (api_error(400, "invalid_request_error", "image exceeds 5 MB maximum"), 502, "Claude API error (400)"),
    ],
)
def test_api_errors_from_the_real_sdk_become_clear_http_errors(settings, error, status, detail_start) -> None:
    api = StubClaudeAPI([error])
    client = TestClient(create_app(settings, client=api.client()))
    response = client.post("/api/chat", json={"message": "gandum", "images": [photo_b64()]})
    assert response.status_code == status
    assert response.json()["detail"].startswith(detail_start)
