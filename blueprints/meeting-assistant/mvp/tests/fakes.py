"""Test doubles: scripted Claude responses and a scripted transcriber, so tests run offline with no API key."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from anthropic.types.beta import BetaMessage

from app.transcribe import AudioTranscript, TranscriptionError
from app.transcript import Segment, finalize

MEETING_DATE = "2026-11-23"  # a Monday

# Three speakers, far enough apart in time that no cues are merged: S1, S2, S3.
VTT = """WEBVTT

00:00:01.000 --> 00:00:05.000
<v Ayesha Khan>Let's move the launch to the eighth of December.</v>

00:00:20.000 --> 00:00:26.000
<v Bilal Raza>I will fix the checkout bug by Thursday.</v>

00:00:40.000 --> 00:00:45.000
<v Sara Malik>Should we offer free delivery? Let's decide next meeting.</v>
"""


def good_notes(**overrides: Any) -> dict[str, Any]:
    """Notes for VTT that pass every check."""
    notes: dict[str, Any] = {
        "title": "Product sync",
        "summary": "The team moved the launch and planned a checkout fix.",
        "topics": [{"title": "Launch date", "summary": "The launch moves to 8 December.", "segments": ["S1"]}],
        "decisions": [
            {"decision": "Move the launch to 8 December.", "segments": ["S1"],
             "quote": "move the launch to the eighth of December"}
        ],
        "action_items": [
            {"task": "Fix the checkout bug", "owner": "Bilal", "due_text": "by Thursday", "due_date": "2026-11-26",
             "segments": ["S2"], "quote": "I will fix the checkout bug by Thursday"}
        ],
        "open_questions": [{"question": "Should we offer free delivery?", "segments": ["S3"]}],
    }
    notes.update(overrides)
    return notes


def item(task: str = "Fix the checkout bug", owner: str = "Bilal", due_date: str = "", due_text: str = "",
         segments: list[str] | None = None, quote: str = "I will fix the checkout bug by Thursday") -> dict[str, Any]:
    return {"task": task, "owner": owner, "due_text": due_text, "due_date": due_date,
            "segments": ["S2"] if segments is None else segments, "quote": quote}


def message(
    content: list[dict[str, Any]],
    stop_reason: str = "end_turn",
    *,
    input_tokens: int = 5000,
    output_tokens: int = 1200,
    model: str = "claude-opus-5-5",
) -> BetaMessage:
    """Build a real SDK response object, exactly like the API would return it."""
    return BetaMessage.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
        }
    )


def notes_message(notes: dict[str, Any] | None = None, **kwargs: Any) -> BetaMessage:
    body = good_notes() if notes is None else notes
    return message(
        [{"type": "thinking", "thinking": "", "signature": "sig-1"}, {"type": "text", "text": json.dumps(body)}],
        **kwargs,
    )


class _FakeStream:
    def __init__(self, response: Any):
        self.response = response

    def __enter__(self) -> _FakeStream:
        if isinstance(self.response, Exception):
            raise self.response
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def get_final_message(self) -> Any:
        return self.response


class FakeClient:
    """Stands in for `anthropic.Anthropic()`. `beta.messages.stream` returns the scripted responses in order;
    an Exception in the list is raised instead. Every request is recorded as a deep copy."""

    def __init__(self, responses: list[Any] | None = None):
        self.responses = list(responses or [])
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs: Any) -> _FakeStream:
        self.requests.append(copy.deepcopy(kwargs))
        if not self.responses:
            raise AssertionError("The code made more API calls than the test scripted")
        return _FakeStream(self.responses.pop(0))


def audio_result(texts: list[str] | None = None, language: str = "en", duration: float = 600.0) -> AudioTranscript:
    """A transcript as speech-to-text would return it: timed pieces, no speaker names."""
    texts = texts or ["Let's move the launch to the eighth of December.", "I will fix the checkout bug by Thursday."]
    raw = [Segment(id="", start=i * 30.0, end=i * 30.0 + 5, speaker="", text=t) for i, t in enumerate(texts)]
    return AudioTranscript(segments=finalize(raw), language=language, duration_seconds=duration)


class FakeTranscriber:
    """Stands in for WhisperTranscriber: returns (or raises) the scripted results in order."""

    def __init__(self, results: list[AudioTranscript | TranscriptionError] | None = None):
        self.results = list(results or [])
        self.calls: list[dict[str, Any]] = []
        self.loaded = False

    def transcribe(self, path: Path, *, language: str | None, max_seconds: float, on_progress: Any) -> AudioTranscript:
        self.calls.append({"path": path, "exists": path.exists(), "language": language, "max_seconds": max_seconds})
        if not self.results:
            raise AssertionError("The code transcribed more often than the test scripted")
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        on_progress(0.5)
        on_progress(1.0)
        return result
