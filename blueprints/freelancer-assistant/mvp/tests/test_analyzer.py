"""The job analysis request, and what happens with every kind of reply."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from app.analyzer import ANALYSIS_SCHEMA, JobAnalyzer, JobContext, build_system
from app.llm import AgentError
from app.profile import load_profile
from tests.fakes import GOOD_POST, PROFILE, FakeClient, analysis_message, good_analysis, json_message, message

PROFILE_OBJ = load_profile(PROFILE)
CTX = JobContext(platform="Upwork", client_timezone="America/New_York", today=date(2026, 11, 19))


def analyze(responses: list[Any], settings, **overrides: Any) -> tuple[JobAnalyzer, FakeClient]:
    client = FakeClient(responses)
    return JobAnalyzer(client, replace(settings, **overrides)), client


def _objects(schema: dict[str, Any]):
    """Every object schema inside `schema`, including itself."""
    if schema.get("type") == "object":
        yield schema
        for child in schema["properties"].values():
            yield from _objects(child)
    elif schema.get("type") == "array":
        yield from _objects(schema["items"])


def test_schema_follows_the_structured_output_rules() -> None:
    # Structured outputs need every object closed and every property listed as required.
    objects = list(_objects(ANALYSIS_SCHEMA))
    assert len(objects) == 9
    for obj in objects:
        assert obj["additionalProperties"] is False
        assert sorted(obj["required"]) == sorted(obj["properties"])
    text = json.dumps(ANALYSIS_SCHEMA)
    for unsupported in ("minimum", "maximum", "maxLength", "minLength", "maxItems"):
        assert unsupported not in text


def test_request_settings(settings) -> None:
    analyzer, client = analyze([analysis_message()], settings)
    analyzer.analyze(GOOD_POST, PROFILE_OBJ, CTX)
    [request] = client.requests
    assert request["model"] == "claude-opus-5-5"
    assert request["max_tokens"] == 32000
    assert request["output_config"] == {"effort": "medium", "format": {"type": "json_schema", "schema": ANALYSIS_SCHEMA}}
    assert request["betas"] == ["server-side-fallback-2026-07-01"] and request["fallbacks"] == "default"
    for removed in ("thinking", "temperature", "tools", "tool_choice"):
        assert removed not in request


def test_haiku_gets_no_fallbacks(settings) -> None:
    analyzer, client = analyze([analysis_message(model="claude-haiku-5-5")], settings, model="claude-haiku-5-5")
    analyzer.analyze(GOOD_POST, PROFILE_OBJ, CTX)
    assert "fallbacks" not in client.requests[0] and "betas" not in client.requests[0]


def test_profile_is_a_cached_block_after_the_instructions(settings) -> None:
    instructions, profile = build_system(PROFILE_OBJ, settings)
    assert "cache_control" not in instructions
    assert profile["cache_control"] == {"type": "ephemeral"}
    assert "At most 3000 characters" in instructions["text"]
    assert "written in English" in instructions["text"]  # the sample profile's explain_language
    assert profile["text"].startswith("<profile>\nName: Hina Qureshi")
    assert "[K1] React" in profile["text"] and "[P1] Clinic booking dashboard" in profile["text"]
    assert "[A1] WordPress themes" in profile["text"]


def test_the_cached_prefix_is_the_same_for_every_job(settings) -> None:
    analyzer, client = analyze([analysis_message(), analysis_message()], settings)
    analyzer.analyze(GOOD_POST, PROFILE_OBJ, CTX)
    analyzer.analyze("Another post", PROFILE_OBJ, JobContext(today=date(2026, 11, 20)))
    first, second = client.requests
    assert first["system"] == second["system"]  # the date and the post live in the user message
    assert first["messages"] != second["messages"]


def test_user_message_holds_the_post_and_the_details(settings) -> None:
    analyzer, client = analyze([analysis_message()], settings)
    analyzer.analyze(GOOD_POST, PROFILE_OBJ, CTX)
    [user] = client.requests[0]["messages"]
    assert user["role"] == "user"
    content = user["content"]
    assert content.startswith("<job_post>\nReact + Django developer")
    assert "- Platform: Upwork" in content
    assert "- Client time zone: America/New_York" in content
    assert "- Today's date: 2026-11-19" in content


def test_missing_details_are_marked_not_given(settings) -> None:
    analyzer, client = analyze([analysis_message()], settings)
    analyzer.analyze(GOOD_POST, PROFILE_OBJ, JobContext())
    content = client.requests[0]["messages"][0]["content"]
    assert "- Platform: (not given)" in content and "- Today's date: unknown" in content


def test_good_reply_is_returned_with_usage(settings) -> None:
    analyzer, _ = analyze([analysis_message(input_tokens=2000, cache_read=1500, output_tokens=2500)], settings)
    raw, usage = analyzer.analyze(GOOD_POST, PROFILE_OBJ, CTX)
    assert raw == good_analysis()
    assert (usage.input_tokens, usage.cache_read_input_tokens, usage.output_tokens) == (2000, 1500, 2500)
    # 2,000 x $4 + 1,500 x $0.20 + 2,500 x $20, per million tokens
    assert usage.cost_usd == pytest.approx(0.0583)


@pytest.mark.parametrize(
    ("reply", "code", "status"),
    [
        (message([], "refusal"), "refused", 422),
        (message([{"type": "text", "text": '{"job_title": "cut o'}], "max_tokens"), "truncated", 502),
        (message([{"type": "text", "text": "not json"}]), "invalid_output", 502),
        (json_message({**good_analysis(), "score": 99}), "invalid_output", 502),  # a field the schema doesn't have
        (json_message({k: v for k, v in good_analysis().items() if k != "proposal"}), "invalid_output", 502),
    ],
)
def test_unusable_replies_raise_with_the_tokens_paid_for(settings, reply, code, status) -> None:
    analyzer, _ = analyze([reply], settings)
    with pytest.raises(AgentError) as caught:
        analyzer.analyze(GOOD_POST, PROFILE_OBJ, CTX)
    assert (caught.value.code, caught.value.status) == (code, status)
    assert caught.value.usage is not None and caught.value.usage.model_calls == 1


def test_cost_is_priced_by_the_model_that_answered(settings) -> None:
    # A server-side fallback can answer with another model; price what actually ran.
    analyzer, _ = analyze([analysis_message(model="claude-sonnet-5-5")], settings)
    _, usage = analyzer.analyze(GOOD_POST, PROFILE_OBJ, CTX)
    assert usage.cost_usd == pytest.approx(3000 * 2 / 1e6 + 1500 * 10 / 1e6)


def test_unknown_model_shows_no_cost(settings) -> None:
    analyzer, _ = analyze([analysis_message(model="claude-future-9")], settings)
    _, usage = analyzer.analyze(GOOD_POST, PROFILE_OBJ, CTX)
    assert usage.cost_usd is None
