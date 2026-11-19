from dataclasses import replace

import pytest

from app.llm import AgentError
from app.planner import PLAN_SCHEMA, Planner
from tests.conftest import TODAY
from tests.fakes import FakeClient, message, plan_message, text


def _planner(settings, responses, **overrides):
    client = FakeClient(responses)
    return Planner(client, replace(settings, **overrides)), client


def test_plan_request_uses_structured_output_and_keeps_the_system_prompt_stable(settings) -> None:
    planner, client = _planner(settings, [plan_message(["What grew?"])])
    planner.plan("How fast is rooftop solar growing?", TODAY)

    request = client.requests[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["output_config"] == {"effort": "medium", "format": {"type": "json_schema", "schema": PLAN_SCHEMA}}
    assert request["fallbacks"] == "default"
    assert request["betas"] == ["server-side-fallback-2026-07-01"]
    assert "at most 4 sub-questions" in request["system"]
    assert TODAY not in request["system"]  # volatile data stays out of the system prompt
    user_text = request["messages"][0]["content"]
    assert f"Today's date: {TODAY}" in user_text
    assert "<question>\nHow fast is rooftop solar growing?\n</question>" in user_text
    for removed in ("temperature", "thinking", "tool_choice", "tools"):
        assert removed not in request


def test_plan_is_cleaned_deduplicated_and_cut_to_the_limit(settings) -> None:
    response = plan_message(
        ["  What   grew? ", "What grew", "", "Why?", "Who pays?", "What next?", "Extra one?"],
        title="  Solar  growth ",
        assumptions=" Assuming Pakistan. ",
    )
    planner, _ = _planner(settings, [response])
    plan, usage = planner.plan("How fast is rooftop solar growing?", TODAY)

    assert plan.title == "Solar growth"
    assert plan.assumptions == "Assuming Pakistan."
    assert [s.question for s in plan.sub_questions] == ["What grew?", "Why?", "Who pays?", "What next?"]
    assert usage.model_calls == 1 and usage.input_tokens == 1000


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (message([], "refusal"), "refused"),
        (message([text('{"title": "x", "assu')], "max_tokens"), "truncated"),
        (message([text("not json")]), "invalid_output"),
        (message([text('{"title": "x", "assumptions": "", "sub_questions": [], "extra": 1}')]), "invalid_output"),
        (plan_message([]), "empty_plan"),
    ],
)
def test_bad_planner_replies_become_clear_errors(settings, response, code) -> None:
    planner, _ = _planner(settings, [response])
    with pytest.raises(AgentError) as info:
        planner.plan("A question about something", TODAY)
    assert info.value.code == code


def test_models_without_fallback_support_do_not_send_it(settings) -> None:
    planner, client = _planner(settings, [plan_message(["Q?"])], model="claude-haiku-5-5")
    planner.plan("A question about something", TODAY)
    assert "fallbacks" not in client.requests[0]
    assert "betas" not in client.requests[0]
