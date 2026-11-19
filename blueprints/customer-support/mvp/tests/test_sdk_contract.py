"""Contract tests: the REAL Anthropic SDK, with only the network replaced.

The other tests use `FakeClient`, which accepts any keyword argument. These tests
build a real `anthropic.Anthropic` client whose HTTP transport is a local stub, so
the SDK itself validates our parameters, serializes the exact JSON body and
headers that would go to the Claude API, and parses Claude-shaped responses back
into SDK objects. No API key, no network, no cost.

What this cannot prove: that the live API accepts the request. Run the app once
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

from app.agent import REFUSAL_TEXT, SupportAgent
from app.main import create_app

KB_SOURCE = "kb://returns-and-refunds#return-window"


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
            "input_tokens": 1200,
            "output_tokens": 80,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 1000,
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
            {
                "method": request.method,
                "url": str(request.url),
                "headers": request.headers,
                "body": json.loads(request.content),
            }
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
def make_real_agent(settings, db, kb):
    def _make(responses: list[tuple[int, dict[str, Any]]], **overrides: Any) -> tuple[SupportAgent, StubClaudeAPI]:
        api = StubClaudeAPI(responses)
        return SupportAgent(api.client(), replace(settings, **overrides), db, kb), api

    return _make


# Two scripted Claude turns: search the help center, then answer with a citation.
SEARCH_TURN = [
    {"type": "thinking", "thinking": "", "signature": "sig-turn-1"},
    {"type": "tool_use", "id": "toolu_01", "name": "search_knowledge_base", "input": {"query": "return window"}},
]
ANSWER_TURN = [
    {
        "type": "text",
        "text": "You can return most items within 30 days of delivery.",
        "citations": [
            {
                "type": "search_result_location",
                "source": KB_SOURCE,
                "title": "Returns and Refunds > Return window",
                "cited_text": "You can return most items within 30 days of delivery.",
                "search_result_index": 0,
                "start_block_index": 0,
                "end_block_index": 1,
            }
        ],
    }
]


def user_side_citations(messages: list[dict[str, Any]]) -> list[Any]:
    """Every non-empty `citations` list on a text block inside a user message.

    API version 2026-10-21 rejects these (directly, in search_result, or in tool_result).
    """
    found: list[Any] = []

    def walk(blocks: Any) -> None:
        if not isinstance(blocks, list):
            return
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and block.get("citations"):
                found.append(block["citations"])
            walk(block.get("content"))

    for message in messages:
        if message["role"] == "user":
            walk(message["content"])
    return found


def test_first_request_matches_the_claude_api_contract(make_real_agent, db) -> None:
    agent, api = make_real_agent([(200, wire_message(SEARCH_TURN, "tool_use")), (200, wire_message(ANSWER_TURN))])
    conversation_id = db.create_conversation()

    agent.reply(conversation_id, "How long do I have to return something?")

    first = api.requests[0]
    assert first["method"] == "POST"
    assert first["url"].startswith("https://api.anthropic.com/v1/messages")
    headers = first["headers"]
    # SDK 2.x sends the key as a Bearer token; older SDKs used x-api-key.
    assert "Bearer sk-ant-test-key" in (headers.get("authorization"), f"Bearer {headers.get('x-api-key')}")
    assert headers["anthropic-version"] == anthropic._constants.ANTHROPIC_API_VERSION
    assert "server-side-fallback-2026-07-01" in headers["anthropic-beta"].split(",")

    body = first["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["max_tokens"] == 16000
    assert body["output_config"] == {"effort": "medium"}
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["fallbacks"] == "default"
    assert "betas" not in body  # the SDK moves betas into the anthropic-beta header
    # Claude Opus 5.5: no thinking config (it can't be disabled), no sampling params, no forced tool use.
    for removed in ("thinking", "temperature", "top_p", "top_k", "tool_choice"):
        assert removed not in body
    assert body["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "How long do I have to return something?"}]}
    ]
    assert {t["name"] for t in body["tools"]} == {
        "search_knowledge_base",
        "get_order_status",
        "request_refund",
        "create_ticket",
    }
    for tool in body["tools"]:
        assert tool["strict"] is True
        assert tool["input_schema"]["additionalProperties"] is False


def test_tool_results_and_citations_round_trip_through_the_sdk(make_real_agent, db) -> None:
    agent, api = make_real_agent([(200, wire_message(SEARCH_TURN, "tool_use")), (200, wire_message(ANSWER_TURN))])
    conversation_id = db.create_conversation()

    reply = agent.reply(conversation_id, "How long do I have to return something?")

    # The SDK parsed Claude's citation into our reply.
    assert reply.text == "You can return most items within 30 days of delivery."
    assert [c.source for c in reply.citations] == [KB_SOURCE]
    assert reply.usage == {"input_tokens": 2400, "output_tokens": 160, "cache_read_input_tokens": 2000}

    second = api.requests[1]["body"]["messages"]
    # The assistant turn goes back exactly as Claude sent it (thinking signature included).
    assert second[1] == {"role": "assistant", "content": SEARCH_TURN}
    # One user message holding the tool result, with citable search_result blocks.
    assert second[2]["role"] == "user"
    [result] = second[2]["content"]
    assert result["type"] == "tool_result"
    assert result["tool_use_id"] == "toolu_01"
    assert result["content"], "the search should return at least one article section"
    for block in result["content"]:
        assert block["type"] == "search_result"
        assert block["source"].startswith("kb://")
        assert block["citations"] == {"enabled": True}
        assert all(part["type"] == "text" and part["text"] for part in block["content"])
    assert user_side_citations(second) == []


def test_next_turn_replays_history_unchanged(make_real_agent, db) -> None:
    agent, api = make_real_agent(
        [
            (200, wire_message(SEARCH_TURN, "tool_use")),
            (200, wire_message(ANSWER_TURN)),
            (200, wire_message([{"type": "text", "text": "You're welcome!"}])),
        ]
    )
    conversation_id = db.create_conversation()
    agent.reply(conversation_id, "How long do I have to return something?")
    agent.reply(conversation_id, "Thanks!")

    earlier = api.requests[1]["body"]["messages"]
    latest = api.requests[2]["body"]["messages"]
    # Append-only: the earlier request is an exact prefix, then Claude's answer, then the new message.
    assert latest[: len(earlier)] == earlier
    assert latest[len(earlier)] == {"role": "assistant", "content": ANSWER_TURN}
    assert latest[len(earlier) + 1] == {"role": "user", "content": [{"type": "text", "text": "Thanks!"}]}
    # Assistant-side citations are allowed; user-side ones are not.
    assert user_side_citations(latest) == []


def test_models_without_server_side_fallbacks_get_no_fallback_params(make_real_agent, db) -> None:
    agent, api = make_real_agent([(200, wire_message([{"type": "text", "text": "Hi!"}]))], model="claude-haiku-5-5")
    agent.reply(db.create_conversation(), "hi")

    request = api.requests[0]
    assert request["body"]["model"] == "claude-haiku-5-5"
    assert "fallbacks" not in request["body"]
    assert "server-side-fallback-2026-07-01" not in request["headers"].get("anthropic-beta", "")


def test_server_side_fallback_block_is_echoed_back_in_place(make_real_agent, db) -> None:
    fallback_turn = [
        {
            "type": "fallback",
            "from": {"model": "claude-opus-5-5"},
            "to": {"model": "claude-opus-4-8"},
            "trigger": {"type": "refusal", "category": "cyber"},
        },
        {"type": "text", "text": "Here is how our returns work."},
    ]
    agent, api = make_real_agent(
        [
            (200, wire_message(fallback_turn, model="claude-opus-4-8")),
            (200, wire_message([{"type": "text", "text": "Anything else?"}])),
        ]
    )
    conversation_id = db.create_conversation()

    first = agent.reply(conversation_id, "How do returns work?")
    assert first.text == "Here is how our returns work."
    agent.reply(conversation_id, "ok")

    # The block keeps its wire name `from` (the SDK attribute is `from_`) and its position.
    assert api.requests[1]["body"]["messages"][1] == {"role": "assistant", "content": fallback_turn}


def test_refusal_is_parsed_and_handed_to_a_human(make_real_agent, db) -> None:
    refusal = wire_message(
        [],
        "refusal",
        stop_details={"type": "refusal", "category": "cyber", "explanation": "Declined by a safety classifier."},
    )
    agent, api = make_real_agent([(200, refusal), (200, wire_message([{"type": "text", "text": "Sure."}]))])
    conversation_id = db.create_conversation()

    reply = agent.reply(conversation_id, "something that gets declined")
    assert reply.stop_reason == "refusal"
    assert reply.text == REFUSAL_TEXT
    assert reply.escalated

    # The conversation can continue: history ends with a non-empty assistant turn.
    agent.reply(conversation_id, "ok, where is my order?")
    replayed = api.requests[1]["body"]["messages"]
    assert replayed[1] == {"role": "assistant", "content": [{"type": "text", "text": REFUSAL_TEXT}]}


@pytest.mark.parametrize(
    ("error", "status", "detail_start"),
    [
        (api_error(401, "authentication_error", "invalid x-api-key"), 500, "Claude API key is invalid"),
        (api_error(429, "rate_limit_error", "rate limited"), 503, "We're busy right now"),
        (api_error(529, "overloaded_error", "Overloaded"), 502, "Claude API error (529)"),
        (api_error(400, "invalid_request_error", "bad request"), 502, "Claude API error (400)"),
    ],
)
def test_api_errors_from_the_real_sdk_become_clear_http_errors(settings, error, status, detail_start) -> None:
    api = StubClaudeAPI([error])
    client = TestClient(create_app(settings, client=api.client()))

    response = client.post("/api/chat", json={"message": "hi"})

    assert response.status_code == status
    assert response.json()["detail"].startswith(detail_start)


def test_full_http_flow_with_the_real_sdk(settings) -> None:
    api = StubClaudeAPI([(200, wire_message(SEARCH_TURN, "tool_use")), (200, wire_message(ANSWER_TURN))])
    client = TestClient(create_app(settings, client=api.client()))

    response = client.post("/api/chat", json={"message": "How long do I have to return something?"})

    assert response.status_code == 200
    body = response.json()
    assert body["reply"].startswith("You can return most items within 30 days")
    assert body["citations"] == [
        {
            "source": KB_SOURCE,
            "title": "Returns and Refunds > Return window",
            "cited_text": "You can return most items within 30 days of delivery.",
        }
    ]
    assert body["escalated"] is False
