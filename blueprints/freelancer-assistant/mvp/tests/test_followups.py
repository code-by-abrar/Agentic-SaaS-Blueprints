"""Reminder dates (code) and follow-up drafts (one short Claude call)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from app.followups import FOLLOW_UP_SCHEMA, FollowUpWriter, schedule
from app.llm import AgentError
from tests.fakes import FakeClient, follow_up_message, json_message, message

DETAILS = {
    "job_title": "React + Django clinic booking dashboard",
    "job_summary": "A chain of 4 physiotherapy clinics wants a booking dashboard.",
    "proposal": "Physio clinics running four calendars in spreadsheets...",
    "freelancer": "Hina Qureshi",
    "days_since": 4,
}


@pytest.mark.parametrize(
    ("sent_on", "days", "skip", "expected"),
    [
        # Thursday + 3 = Sunday, moved to Monday; Thursday + 7 = Thursday.
        (date(2026, 11, 19), (3, 7), True, [date(2026, 11, 23), date(2026, 11, 26)]),
        (date(2026, 11, 19), (3, 7), False, [date(2026, 11, 22), date(2026, 11, 26)]),
        # Wednesday + 3 = Saturday and + 4 = Sunday: both land on Monday, so the second moves to Tuesday.
        (date(2026, 11, 18), (3, 4), True, [date(2026, 11, 23), date(2026, 11, 24)]),
        # Friday + 1, 2, 3 = Saturday, Sunday, Monday: Monday, Tuesday, Wednesday.
        (date(2026, 11, 20), (1, 2, 3), True, [date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25)]),
        (date(2026, 11, 20), (1,), False, [date(2026, 11, 21)]),
    ],
)
def test_schedule(sent_on, days, skip, expected) -> None:
    assert schedule(sent_on, days, skip) == expected


def test_request_settings(settings) -> None:
    client = FakeClient([follow_up_message()])
    FollowUpWriter(client, settings).write(number=1, total=2, **DETAILS)
    [request] = client.requests
    assert request["max_tokens"] == 16000
    assert request["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": FOLLOW_UP_SCHEMA}}
    assert request["fallbacks"] == "default"
    assert "At most 800 characters" in request["system"]
    assert "This is follow-up 1 of 2." in request["system"]
    assert "It is the last one" not in request["system"]
    content = request["messages"][0]["content"]
    assert "<proposal_sent>\nPhysio clinics" in content
    assert "Days since the proposal was sent: 4" in content


def test_last_follow_up_closes_politely(settings) -> None:
    client = FakeClient([follow_up_message()])
    FollowUpWriter(client, replace(settings, follow_up_effort="medium")).write(number=2, total=2, **DETAILS)
    [request] = client.requests
    assert "This is follow-up 2 of 2. It is the last one" in request["system"]
    assert request["output_config"]["effort"] == "medium"


def test_message_is_returned_trimmed_with_usage(settings) -> None:
    client = FakeClient([follow_up_message("  Hi again! One idea for the clinics.  ")])
    text, usage = FollowUpWriter(client, settings).write(number=1, total=2, **DETAILS)
    assert text == "Hi again! One idea for the clinics."
    assert (usage.model_calls, usage.input_tokens, usage.output_tokens) == (1, 900, 200)


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (message([], "refusal"), "refused"),
        (message([{"type": "text", "text": '{"mess'}], "max_tokens"), "truncated"),
        (json_message({"text": "wrong field"}), "invalid_output"),
    ],
)
def test_unusable_replies(settings, reply, code) -> None:
    with pytest.raises(AgentError) as caught:
        FollowUpWriter(FakeClient([reply]), settings).write(number=1, total=2, **DETAILS)
    assert caught.value.code == code and caught.value.usage.model_calls == 1
