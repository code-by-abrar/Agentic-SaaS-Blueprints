"""Test doubles: scripted Claude responses, a scripted speech-to-text and a settable clock.

Tests run offline with no API key. Responses are real SDK `BetaMessage` objects, so
the code reads them exactly as it reads the API's.
"""

from __future__ import annotations

import copy
import itertools
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from anthropic.types.beta import BetaMessage

from app.transcribe import Heard, TranscriptionError

# Monday 23 November 2026, 10:00 in Lahore (UTC+5), when every test call happens.
NOW = datetime(2026, 11, 23, 5, 0, tzinfo=timezone.utc)
TODAY = "2026-11-23"  # Monday
TOMORROW = "2026-11-24"  # Tuesday
PHONE = "0300-1234567"
PHONE_E164 = "+923001234567"

_ids = itertools.count(1)


class Clock:
    """Settable time, so tests can move past a hold's expiry."""

    def __init__(self, start: datetime = NOW):
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: float) -> None:
        self.current += timedelta(**kwargs)


def thinking(signature: str = "sig") -> dict[str, Any]:
    return {"type": "thinking", "thinking": "", "signature": signature}


def text(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value}


def tool_use(name: str, args: dict[str, Any], tool_id: str | None = None) -> dict[str, Any]:
    return {"type": "tool_use", "id": tool_id or f"toolu_{next(_ids):04d}", "name": name, "input": args}


def message(
    content: list[dict[str, Any]],
    stop_reason: str | None = None,
    *,
    input_tokens: int = 3000,
    output_tokens: int = 120,
    cache_read: int = 0,
    cache_write: int = 0,
    model: str = "claude-opus-5-5",
) -> BetaMessage:
    """Build a real SDK response object, exactly like the API would return it."""
    if stop_reason is None:
        stop_reason = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
    return BetaMessage.model_validate(
        {
            "id": f"msg_{next(_ids):04d}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                      "cache_read_input_tokens": cache_read, "cache_creation_input_tokens": cache_write},
        }
    )


def reply(value: str, **kwargs: Any) -> BetaMessage:
    """A final spoken reply: a thinking block, then text."""
    return message([thinking(), text(value)], **kwargs)


def calls(*tool_calls: tuple[str, dict[str, Any]], **kwargs: Any) -> BetaMessage:
    """A response that calls one or more tools."""
    return message([thinking(), *(tool_use(name, args) for name, args in tool_calls)], **kwargs)


def hold_args(start_time: str = "11:00", day: str = TOMORROW, service_id: str = "oil_change",
              phone: str = PHONE, name: str = "Ali Raza", car: str = "Honda City 2019") -> dict[str, Any]:
    return {"service_id": service_id, "date": day, "start_time": start_time, "customer_name": name,
            "phone": phone, "car": car}


class FakeClient:
    """Stands in for `anthropic.Anthropic()`. `beta.messages.create` returns the scripted responses in
    order; an Exception in the list is raised instead. Every request is recorded as a deep copy."""

    def __init__(self, responses: list[Any] | None = None):
        self.responses = list(responses or [])
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def script(self, *responses: Any) -> None:
        self.responses.extend(responses)

    def _create(self, **kwargs: Any) -> Any:
        self.requests.append(copy.deepcopy(kwargs))
        if not self.responses:
            raise AssertionError("The code made more API calls than the test scripted")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeSTT:
    """Stands in for WhisperSpeechToText: returns (or raises) the scripted results in order."""

    def __init__(self, results: list[str | TranscriptionError] | None = None):
        self.results = list(results or [])
        self.calls: list[dict[str, Any]] = []
        self.loaded = False

    def transcribe(self, path: Path, *, language: str | None, max_seconds: float, hint: str) -> Heard:
        self.calls.append({"path": path, "exists": path.exists(), "bytes": path.read_bytes() if path.exists() else b"",
                           "language": language, "max_seconds": max_seconds, "hint": hint})
        if not self.results:
            raise AssertionError("The code transcribed more often than the test scripted")
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return Heard(text=result, language=language or "en", seconds=3.0)
