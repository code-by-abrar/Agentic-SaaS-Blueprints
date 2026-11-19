from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from app.llm import AgentError
from app.notes import NOTES_SCHEMA, MeetingContext, NotesWriter, build_user_message
from app.transcript import parse_transcript
from tests.fakes import VTT, FakeClient, good_notes, message, notes_message

SEGMENTS = parse_transcript("sync.vtt", VTT.encode())
CONTEXT = MeetingContext(title="Weekly sync", meeting_date=date(2026, 11, 23), attendees=["Ayesha Khan", "Bilal Raza"])


def write(settings, responses, ctx=CONTEXT, **overrides):
    client = FakeClient(responses)
    writer = NotesWriter(client, replace(settings, **overrides))
    return writer.write(SEGMENTS, ctx), client


def test_request_uses_structured_output_streaming_and_fallbacks(settings) -> None:
    (notes, usage), client = write(settings, [notes_message()])
    assert notes == good_notes()
    assert usage.model_calls == 1 and usage.input_tokens == 5000

    [request] = client.requests
    assert request["model"] == "claude-opus-5-5"
    assert request["max_tokens"] == 32000
    assert request["output_config"] == {"effort": "medium", "format": {"type": "json_schema", "schema": NOTES_SCHEMA}}
    assert request["betas"] == ["server-side-fallback-2026-07-01"]
    assert request["fallbacks"] == "default"
    assert "At most 25 action items" in request["system"]
    assert "Write the notes in English." in request["system"]
    for removed in ("thinking", "temperature", "tool_choice", "tools"):
        assert removed not in request


def test_models_without_server_side_fallbacks_get_none(settings) -> None:
    _, client = write(settings, [notes_message(model="claude-haiku-5-5")], model="claude-haiku-5-5")
    assert "fallbacks" not in client.requests[0] and "betas" not in client.requests[0]


@pytest.mark.parametrize(
    ("code", "phrase"),
    [
        ("roman-ur", "Roman Urdu (Urdu written in Latin letters)"),
        ("ur", "Urdu, in Urdu script"),
        ("same", "the main language of the meeting"),
    ],
)
def test_notes_language_reaches_the_prompt(settings, code, phrase) -> None:
    _, client = write(settings, [notes_message()], ctx=replace(CONTEXT, notes_language=code))
    assert f"Write the notes in {phrase}." in client.requests[0]["system"]


def test_system_prompt_is_the_same_for_every_meeting(settings) -> None:
    # Meeting details go in the user message, so the system prompt never changes (cache-friendly).
    _, first = write(settings, [notes_message()])
    _, second = write(settings, [notes_message()], ctx=MeetingContext(title="Other", attendees=["X"]))
    assert first.requests[0]["system"] == second.requests[0]["system"]


def test_user_message_has_the_transcript_first_then_the_details() -> None:
    text = build_user_message(SEGMENTS, CONTEXT)
    assert text.startswith("<transcript>\n[S1 00:00:01] Ayesha Khan: Let's move the launch")
    assert text.index("</transcript>") < text.index("Meeting date: 2026-11-23")
    assert "Attendees from the user: Ayesha Khan, Bilal Raza" in text
    assert "Speakers labelled in the transcript: Ayesha Khan, Bilal Raza, Sara Malik" in text
    assert text.endswith("Write the meeting notes now.")


def test_user_message_says_what_is_unknown() -> None:
    text = build_user_message(SEGMENTS[:1], MeetingContext())
    assert "Meeting title from the user: (none)" in text
    assert "Meeting date: unknown" in text
    assert "Attendees from the user: (not given)" in text


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (message([], "refusal"), "refused"),
        (notes_message(stop_reason="max_tokens"), "truncated"),
        (message([{"type": "text", "text": "Here are your notes: ..."}]), "invalid_output"),
        (message([{"type": "text", "text": '{"title": "x"}'}]), "invalid_output"),
    ],
)
def test_unusable_replies_raise_and_keep_their_cost(settings, response, code) -> None:
    with pytest.raises(AgentError) as caught:
        write(settings, [response])
    assert caught.value.code == code
    assert caught.value.usage is not None and caught.value.usage.model_calls == 1


def _objects(schema: dict[str, Any]):
    if schema.get("type") == "object":
        yield schema
        for prop in schema["properties"].values():
            yield from _objects(prop)
    elif schema.get("type") == "array":
        yield from _objects(schema["items"])


def test_schema_follows_structured_output_rules() -> None:
    # Every object lists all its properties as required and forbids extra ones.
    for obj in _objects(NOTES_SCHEMA):
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == set(obj["properties"])
