"""Test doubles: scripted Claude responses, so tests run offline with no API key."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from anthropic.types.beta import BetaMessage

from app.config import SAMPLES_DIR

# 06:00 UTC is 11:00 in Karachi on Thursday 19 November 2026.
NOW = datetime(2026, 11, 19, 6, 0, tzinfo=timezone.utc)

PROFILE: dict[str, Any] = json.loads((SAMPLES_DIR / "profile.json").read_text(encoding="utf-8"))
GOOD_POST = (SAMPLES_DIR / "good-fit-booking-dashboard.txt").read_text(encoding="utf-8")
SCAM_POST = (SAMPLES_DIR / "scam-data-entry.txt").read_text(encoding="utf-8")
LOWBALL_POST = (SAMPLES_DIR / "lowball-online-store.txt").read_text(encoding="utf-8")
PKR_POST = (SAMPLES_DIR / "local-restaurant-pkr.txt").read_text(encoding="utf-8")

GOOD_PROPOSAL = """\
Physio clinics running four calendars in spreadsheets is the problem I solved for a 3-doctor clinic: \
a React and Django booking dashboard where patients book online, reception manages the day's schedule, \
and patients get an SMS reminder the day before (https://portfolio.example.com/hina/clinic-booking).

For your four clinics I would build a Django REST Framework API on PostgreSQL with a schedule per clinic, \
and a TypeScript React dashboard for reception. I haven't used Twilio yet, so I would start by connecting \
its API to the same reminder flow I built for the clinic.

Time zones: I would store every appointment in UTC and save each clinic's time zone, so a clinic in \
another state later only needs its zone set.

I have 4 years of experience with React and Django, and I added Stripe Billing to a Django site, so \
booking deposits would be straightforward. I work 2pm to 11pm Pakistan time, which covers 9am to 1pm \
Eastern for the daily check-in."""


def requirement(skill: str, quote: str, match: str = "strong", evidence: list[str] | None = None,
                importance: str = "must") -> dict[str, Any]:
    return {"skill": skill, "importance": importance, "quote": quote, "match": match,
            "evidence": ["K1"] if evidence is None else evidence}


def no_hours() -> dict[str, Any]:
    return {"required": False, "timezone": "", "start": "", "end": "", "min_overlap_hours": 0, "quote": ""}


def good_analysis(**overrides: Any) -> dict[str, Any]:
    """An analysis of GOOD_POST against PROFILE that passes every check: score 95, strong fit."""
    analysis: dict[str, Any] = {
        "job_title": "React + Django clinic booking dashboard",
        "job_summary": "A chain of 4 physiotherapy clinics wants a booking dashboard for reception staff.",
        "requirements": [
            requirement("React", "React front end (TypeScript preferred)", evidence=["K1", "P1", "P3"]),
            requirement("TypeScript", "TypeScript preferred", evidence=["K2", "P3"], importance="nice"),
            requirement("Django REST Framework", "Django REST Framework backend with PostgreSQL", evidence=["K3", "P1"]),
            requirement("PostgreSQL", "with PostgreSQL", evidence=["K5"]),
            requirement("Twilio SMS", "SMS appointment reminders through Twilio", match="partial", evidence=["P1"]),
            requirement("Stripe", "Nice to have: Stripe for taking deposits on bookings", evidence=["K7", "P2"],
                        importance="nice"),
        ],
        "budget": {"type": "hourly", "min": 25, "max": 40, "currency": "USD", "quote": "Budget: $25-$40/hr"},
        "client_hours": {
            "required": True, "timezone": "America/New_York", "start": "09:00", "end": "17:00",
            "min_overlap_hours": 3, "quote": "You must overlap at least 3 hours with US Eastern time (9am-5pm EST)",
        },
        "avoid_hits": [],
        "red_flags": [],
        "client_questions": [
            {"question": "A similar project you built", "quote": "a similar project you built"},
            {"question": "How would you handle clinics in different time zones?",
             "quote": "how you would handle clinics in different time zones later"},
        ],
        "required_phrases": [{"phrase": "Physio", "quote": 'Start your proposal with the word "Physio"'}],
        "fit_summary": "This job closely matches your clinic booking project. Only Twilio is new to you.",
        "proposal": {"text": GOOD_PROPOSAL, "portfolio_used": ["P1", "P2"]},
        "questions_for_client": ["Should patients book online, or only reception?"],
    }
    analysis.update(overrides)
    return analysis


def scam_analysis(**overrides: Any) -> dict[str, Any]:
    analysis = good_analysis(
        job_title="Data entry from home",
        job_summary="Copy-paste data entry, 2 hours a day.",
        requirements=[],
        budget={"type": "hourly", "min": 45, "max": 45, "currency": "USD", "quote": "$45/hour"},
        client_hours=no_hours(),
        red_flags=[
            {"kind": "upfront_payment", "quote": "you must buy our starter kit (software license) for $35",
             "note": "Pay to start."},
            {"kind": "unrealistic_pay", "quote": "$45/hour", "note": "Very high for copy-paste work."},
        ],
        client_questions=[],
        required_phrases=[],
        fit_summary="This looks like a scam.",
        proposal={"text": "I can start data entry today.", "portfolio_used": []},
        questions_for_client=[],
    )
    analysis.update(overrides)
    return analysis


def message(
    content: list[dict[str, Any]],
    stop_reason: str = "end_turn",
    *,
    input_tokens: int = 3000,
    output_tokens: int = 1500,
    cache_read: int = 0,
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
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                      "cache_read_input_tokens": cache_read},
        }
    )


def json_message(body: dict[str, Any], **kwargs: Any) -> BetaMessage:
    return message(
        [{"type": "thinking", "thinking": "", "signature": "sig-1"}, {"type": "text", "text": json.dumps(body)}],
        **kwargs,
    )


def analysis_message(analysis: dict[str, Any] | None = None, **kwargs: Any) -> BetaMessage:
    return json_message(good_analysis() if analysis is None else analysis, **kwargs)


def follow_up_message(text: str = "Hi again! One idea: a shared calendar view for all four clinics.",
                      **kwargs: Any) -> BetaMessage:
    return json_message({"message": text}, input_tokens=900, output_tokens=200, **kwargs)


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
