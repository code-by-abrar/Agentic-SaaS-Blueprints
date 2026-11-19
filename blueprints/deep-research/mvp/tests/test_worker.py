from dataclasses import replace

import pytest

from app.worker import NUDGE_TEXT, SUBMIT_TOOL, ResearchWorker
from tests.conftest import TODAY
from tests.fakes import (
    PAGE_TEXT,
    PAGE_URL,
    QUOTE,
    FakeClient,
    fetch,
    fetch_result,
    finding,
    message,
    search,
    search_results,
    submit,
    text,
    thinking,
    tool_use,
    worker_turn,
)


def _worker(settings, responses, **overrides):
    client = FakeClient(responses)
    return ResearchWorker(client, replace(settings, **overrides)), client


def _research(worker, events=None):
    sink = events if events is not None else []
    return worker.research("Is rooftop solar growing?", "How fast did it grow in 2025?",
                           ["What does it cost?"], TODAY, on_event=sink.append)


def test_tools_carry_the_budgets(settings) -> None:
    worker, _ = _worker(settings, [], max_searches_per_task=3, max_fetches_per_task=2, max_page_tokens=9000)
    search_tool, fetch_tool, submit_tool = worker.tools()
    assert search_tool == {"type": "web_search_20260209", "name": "web_search", "max_uses": 3}
    assert fetch_tool == {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": 2,
                          "max_content_tokens": 9000}
    assert submit_tool is SUBMIT_TOOL
    assert submit_tool["strict"] is True
    assert submit_tool["input_schema"]["additionalProperties"] is False


def test_older_models_get_the_basic_web_tool_versions(settings) -> None:
    worker, _ = _worker(settings, [], worker_model="claude-haiku-5-5")
    search_tool, fetch_tool, _ = worker.tools()
    assert search_tool["type"] == "web_search_20250305"
    assert fetch_tool["type"] == "web_fetch_20250910"


@pytest.mark.parametrize("field", ["allowed_domains", "blocked_domains"])
def test_source_policy_applies_to_search_and_fetch(settings, field) -> None:
    worker, _ = _worker(settings, [], **{field: ("gov.example", "who.int")})
    search_tool, fetch_tool, _ = worker.tools()
    assert search_tool[field] == ["gov.example", "who.int"]
    assert fetch_tool[field] == ["gov.example", "who.int"]


def test_happy_path_returns_checked_findings(settings) -> None:
    worker, client = _worker(settings, [worker_turn()])
    events: list[str] = []
    result = _research(worker, events)

    assert result.status == "done"
    assert [(f.url, f.quote, f.quote_checked) for f in result.findings] == [(PAGE_URL, QUOTE, True)]
    assert result.summary == "Rooftop solar grew fast."
    assert result.gaps == "No data for 2026 yet."
    assert result.stats["searches"] == 1 and result.stats["pages_read"] == 1
    assert result.stats["submitted"] == 1 and result.stats["kept"] == 1
    assert events == ["Searched: rooftop solar growth 2025", f"Read: {PAGE_URL}"]
    assert result.usage.web_search_requests == 1 and result.usage.web_fetch_requests == 1

    request = client.requests[0]
    assert request["model"] == "claude-opus-5-5"
    assert request["output_config"] == {"effort": "medium"}
    assert request["cache_control"] == {"type": "ephemeral"}
    assert "at most 8 findings" in request["system"]
    first = request["messages"][0]["content"][0]["text"]
    assert "Your sub-question: How fast did it grow in 2025?\n" in first
    assert "- What does it cost?" in first
    assert f"Today's date: {TODAY}" in first


def test_pause_turn_is_resumed_by_resending_the_conversation(settings) -> None:
    paused = message(
        [thinking("sig-p"), search("srvtoolu_1", "solar 2025"),
         search_results("srvtoolu_1", [(PAGE_URL, "Solar")]), fetch("srvtoolu_2", PAGE_URL)],
        "pause_turn",
    )
    resumed = message(
        [fetch_result("srvtoolu_2", PAGE_URL, PAGE_TEXT),
         submit("toolu_3", [finding("Grew 40%.", PAGE_URL, QUOTE)])],
        "tool_use",
    )
    worker, client = _worker(settings, [paused, resumed])
    result = _research(worker)

    assert result.status == "done" and len(result.findings) == 1
    second = client.requests[1]["messages"]
    # Same conversation plus the paused assistant turn, and NO extra user message.
    assert [m["role"] for m in second] == ["user", "assistant"]
    assert second[1]["content"][-1] == {"type": "server_tool_use", "id": "srvtoolu_2", "name": "web_fetch",
                                        "input": {"url": PAGE_URL}}
    assert second[1]["content"][2]["content"][0]["encrypted_content"] == "enc-0"
    assert result.stats["continuations"] == 1


def test_too_many_pauses_stop_the_worker(settings) -> None:
    paused = message([search("srvtoolu_1", "solar")], "pause_turn")
    worker, client = _worker(settings, [paused, paused], max_continuations=1)
    result = _research(worker)
    assert result.status == "failed"
    assert "DR_MAX_CONTINUATIONS" in result.error
    assert len(client.requests) == 2


def test_finishing_without_submitting_gets_one_nudge(settings) -> None:
    worker, client = _worker(settings, [message([text("Here is what I found...")]), worker_turn()])
    result = _research(worker)
    assert result.status == "done"
    nudge = client.requests[1]["messages"][-1]
    assert nudge == {"role": "user", "content": [{"type": "text", "text": NUDGE_TEXT}]}


def test_second_finish_without_submitting_fails(settings) -> None:
    worker, _ = _worker(settings, [message([text("Done.")]), message([text("Still done.")])])
    result = _research(worker)
    assert result.status == "failed"
    assert "without submitting" in result.error


def test_invalid_submission_gets_an_error_result_and_a_second_try(settings) -> None:
    bad = message([tool_use("toolu_1", "submit_findings", {"findings": "none", "summary": "", "gaps": ""})],
                  "tool_use")
    worker, client = _worker(settings, [bad, worker_turn()])
    result = _research(worker)
    assert result.status == "done"
    [error_result] = client.requests[1]["messages"][-1]["content"]
    assert error_result["type"] == "tool_result" and error_result["tool_use_id"] == "toolu_1"
    assert error_result["is_error"] is True


def test_refusal_fails_the_worker(settings) -> None:
    worker, _ = _worker(settings, [message([], "refusal")])
    result = _research(worker)
    assert result.status == "failed"
    assert result.error == "Claude declined to research this sub-question."
    assert result.findings == []


def test_invented_quotes_and_unfetched_pages_are_dropped(settings) -> None:
    turn = message(
        [
            fetch("srvtoolu_1", PAGE_URL),
            fetch_result("srvtoolu_1", PAGE_URL, PAGE_TEXT),
            submit("toolu_2", [
                finding("Grew 40%.", PAGE_URL, QUOTE),
                finding("Grew 90%.", PAGE_URL, "Rooftop solar installations grew by 90 percent in 2025"),
                finding("Search snippet only.", "https://other.example/page", "A quote from a page never fetched."),
            ]),
        ],
        "tool_use",
    )
    worker, _ = _worker(settings, [turn])
    result = _research(worker)
    assert [f.claim for f in result.findings] == ["Grew 40%."]
    assert result.stats["dropped"]["quote_not_found"] == 1
    assert result.stats["dropped"]["not_fetched"] == 1
