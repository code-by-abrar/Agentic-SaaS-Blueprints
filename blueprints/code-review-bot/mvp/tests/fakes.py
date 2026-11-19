"""Test doubles: scripted Claude responses, so tests run offline with no API key."""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace
from typing import Any

from anthropic.types.beta import BetaMessage


def comment(path: str, line: int, severity: str = "high", category: str = "bug", title: str = "A problem",
            body: str = "Why it matters and how to fix it.", suggestion: str = "") -> dict[str, Any]:
    return {"path": path, "line": line, "severity": severity, "category": category,
            "title": title, "body": body, "suggestion": suggestion}


def review_message(comments: list[dict[str, Any]], summary: str = "Adds a feature.", *,
                   stop_reason: str = "end_turn", text: str | None = None,
                   thinking: bool = True) -> BetaMessage:
    """A real SDK response object, shaped like a structured-output reply."""
    content: list[dict[str, Any]] = []
    if thinking:
        content.append({"type": "thinking", "thinking": "", "signature": "sig-abc"})
    body = text if text is not None else json.dumps({"summary": summary, "comments": comments})
    if body:
        content.append({"type": "text", "text": body})
    return BetaMessage.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1500, "output_tokens": 400},
        }
    )


class _FakeStream:
    def __init__(self, response: Any):
        self.response = response

    def __enter__(self) -> "_FakeStream":
        if isinstance(self.response, Exception):
            raise self.response
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def get_final_message(self) -> Any:
        return self.response


class FakeClient:
    """Stands in for `anthropic.Anthropic()`.

    `client.beta.messages.stream(...)` returns the scripted responses in order
    (an Exception in the list is raised instead) and records every request.
    """

    def __init__(self, responses: list[Any]):
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs: Any) -> _FakeStream:
        self.requests.append(copy.deepcopy(kwargs))
        if not self.responses:
            raise AssertionError("The reviewer made more API calls than the test scripted")
        return _FakeStream(self.responses.pop(0))
