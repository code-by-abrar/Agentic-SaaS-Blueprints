"""Test doubles: scripted Claude responses, so tests run offline with no API key."""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any

from anthropic.types.beta import BetaMessage


def text(value: str, citations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    block: dict[str, Any] = {"type": "text", "text": value}
    if citations is not None:
        block["citations"] = citations
    return block


def thinking(signature: str = "sig-abc") -> dict[str, Any]:
    return {"type": "thinking", "thinking": "", "signature": signature}


def tool_use(tool_id: str, name: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}


def citation(source: str, title: str, cited_text: str, index: int = 0) -> dict[str, Any]:
    return {
        "type": "search_result_location",
        "source": source,
        "title": title,
        "cited_text": cited_text,
        "search_result_index": index,
        "start_block_index": 0,
        "end_block_index": 1,
    }


def message(
    content: list[dict[str, Any]],
    stop_reason: str = "end_turn",
    input_tokens: int = 100,
    output_tokens: int = 20,
) -> BetaMessage:
    """Build a real SDK response object, exactly like the API would return it."""
    return BetaMessage.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
        }
    )


class FakeClient:
    """Stands in for `anthropic.Anthropic()`.

    Returns the scripted responses in order (an Exception in the list is raised
    instead) and records a deep copy of every request for assertions.
    """

    def __init__(self, responses: list[Any]):
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.requests.append(copy.deepcopy(kwargs))
        if not self.responses:
            raise AssertionError("The agent made more API calls than the test scripted")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response
