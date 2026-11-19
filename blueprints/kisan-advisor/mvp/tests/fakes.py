"""Test doubles: scripted Claude responses and generated photos, so tests run offline with no API key."""

from __future__ import annotations

import base64
import copy
import io
from types import SimpleNamespace
from typing import Any

from anthropic.types.beta import BetaMessage
from PIL import Image


def text(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value}


def thinking(signature: str = "sig-abc") -> dict[str, Any]:
    return {"type": "thinking", "thinking": "", "signature": signature}


def tool_use(tool_id: str, name: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}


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


def photo_bytes(
    size: tuple[int, int] = (400, 300),
    color: tuple[int, ...] = (60, 140, 60),
    fmt: str = "JPEG",
    mode: str = "RGB",
    **save_args: Any,
) -> bytes:
    """A plain generated image. Different colours give different bytes (and hashes)."""
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, format=fmt, **save_args)
    return out.getvalue()


def photo_b64(**kwargs: Any) -> str:
    return "data:image/jpeg;base64," + base64.standard_b64encode(photo_bytes(**kwargs)).decode("ascii")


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
