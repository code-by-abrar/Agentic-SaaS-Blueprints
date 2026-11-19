import anthropic
import httpx
import pytest

from app.llm import AgentError
from tests.fakes import (
    PAGE_URL,
    message,
    plan_message,
    report_message,
    text,
    worker_turn,
)

QUESTION = "How fast is rooftop solar growing?"
OTHER_URL = "https://example.net/costs"
OTHER_TEXT = "Panel prices fell 12 percent in 2025 while labour costs rose."
OTHER_QUOTE = "Panel prices fell 12 percent in 2025"


def connection_error() -> anthropic.APIConnectionError:
    return anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))


def test_plan_waits_for_approval_and_searches_nothing(make_service) -> None:
    service, client = make_service([plan_message(["How fast?", "What does it cost?"], assumptions="Worldwide.")])
    job_id = service.create_plan(QUESTION)

    job = service.job_detail(job_id)
    assert job["status"] == "awaiting_approval"
    assert job["assumptions"] == "Worldwide."
    assert [t["question"] for t in job["tasks"]] == ["How fast?", "What does it cost?"]
    assert all(t["status"] == "pending" for t in job["tasks"])
    assert len(client.requests) == 1  # only the planner ran
    assert job["usage"]["model_calls"] == 1
    assert job["budget"] == {"max_subquestions": 4, "max_searches_per_task": 5, "max_fetches_per_task": 5}


def test_full_run_produces_a_cited_report(make_service) -> None:
    service, client = make_service(
        [
            plan_message(["How fast?", "What does it cost?"]),
            worker_turn(prefix="a"),
            worker_turn(url=OTHER_URL, page_text=OTHER_TEXT, quote=OTHER_QUOTE, prefix="b"),
            report_message(),
        ]
    )
    job_id = service.create_plan(QUESTION)
    service.start(job_id)

    job = service.job_detail(job_id)
    assert job["status"] == "done", job["error"]
    assert job["report"]["markdown"].startswith("# Solar in 2025")
    assert "40 percent in 2025.[1]" in job["report"]["markdown"]
    assert job["report"]["full_markdown"].rstrip().endswith(f"2. [Solar Report 2026]({OTHER_URL})")
    assert job["report"]["citations"][0]["url"] == PAGE_URL
    assert [(s["number"], s["url"]) for s in job["sources"]] == [(1, PAGE_URL), (2, OTHER_URL)]
    assert job["sources"][1]["findings"][0]["quote"] == OTHER_QUOTE
    assert job["sources"][1]["findings"][0]["task_position"] == 1
    assert [t["status"] for t in job["tasks"]] == ["done", "done"]
    assert job["tasks"][0]["stats"]["kept"] == 1
    assert job["warnings"] == []
    assert job["usage"]["model_calls"] == 4
    assert job["usage"]["web_search_requests"] == 2
    assert job["usage"]["cost_usd"] > 0
    messages = [e["message"] for e in job["events"]]
    assert "[1] Searched: rooftop solar growth 2025" in messages
    assert messages[-1] == "Report ready: 1 of 2 statements cited."

    # The writer only saw the two checked quotes, as citable search results.
    writer_request = client.requests[-1]
    blocks = [b for b in writer_request["messages"][0]["content"] if b["type"] == "search_result"]
    assert [b["source"] for b in blocks] == [PAGE_URL, OTHER_URL]


def test_edited_plan_replaces_the_sub_questions(make_service) -> None:
    service, client = make_service([plan_message(["Old one?", "Old two?"]), worker_turn(), report_message()])
    job_id = service.create_plan(QUESTION)
    service.start(job_id, ["  My own   question?  "])

    job = service.job_detail(job_id)
    assert [t["question"] for t in job["tasks"]] == ["My own question?"]
    assert job["status"] == "done"
    assert "Your sub-question: My own question?\n" in client.requests[1]["messages"][0]["content"][0]["text"]


@pytest.mark.parametrize(
    "sub_questions",
    [[], ["ok?"], ["x" * 501], ["One?", "Two?", "Three?", "Four?", "Five?"]],
)
def test_invalid_edits_are_rejected_before_anything_runs(make_service, sub_questions) -> None:
    service, client = make_service([plan_message(["Fine question?"])])
    job_id = service.create_plan(QUESTION)
    with pytest.raises(AgentError) as info:
        service.start(job_id, sub_questions)
    assert info.value.status == 422
    assert service.job_detail(job_id)["status"] == "awaiting_approval"
    assert len(client.requests) == 1


def test_a_job_can_only_start_once(make_service) -> None:
    service, _ = make_service([plan_message(["Q one?"]), worker_turn(), report_message()])
    job_id = service.create_plan(QUESTION)
    service.start(job_id)
    with pytest.raises(AgentError) as info:
        service.start(job_id)
    assert info.value.status == 409


def test_no_evidence_means_no_report(make_service) -> None:
    empty_submit = message([text("Nothing found.")])
    service, client = make_service([plan_message(["Q one?"]), empty_submit, empty_submit])
    job_id = service.create_plan(QUESTION)
    service.start(job_id)

    job = service.job_detail(job_id)
    assert job["status"] == "failed"
    assert job["error"].startswith("No usable evidence was found")
    assert job["report"] is None
    assert not any(client.streamed)  # the writer was never called


def test_one_failed_worker_does_not_sink_the_job(make_service) -> None:
    service, client = make_service(
        [plan_message(["Works?", "Breaks?"]), worker_turn(), connection_error(), report_message()]
    )
    job_id = service.create_plan(QUESTION)
    service.start(job_id)

    job = service.job_detail(job_id)
    assert job["status"] == "done"
    assert [t["status"] for t in job["tasks"]] == ["done", "failed"]
    assert job["tasks"][1]["error"] == "Could not reach the Claude API. Please try again."
    assert job["warnings"][0].startswith("1 of 2 sub-questions could not be researched")
    assert "2. Breaks?\n   Not researched" in client.requests[-1]["messages"][0]["content"][0]["text"]


def test_writer_failure_fails_the_job_with_a_clear_message(make_service) -> None:
    service, _ = make_service([plan_message(["Q one?"]), worker_turn(), connection_error()])
    job_id = service.create_plan(QUESTION)
    service.start(job_id)

    job = service.job_detail(job_id)
    assert job["status"] == "failed"
    assert job["error"] == "Could not reach the Claude API. Please try again."
    assert job["events"][-1]["message"].startswith("Failed:")


def test_workers_run_in_parallel_and_results_keep_plan_order(make_service) -> None:
    questions = ["First?", "Second?", "Third?"]
    service, client = make_service(
        [plan_message(questions), report_message()],
        workers={
            "First?": [worker_turn(prefix="a")],
            "Second?": [worker_turn(url=OTHER_URL, page_text=OTHER_TEXT, quote=OTHER_QUOTE, prefix="b")],
            "Third?": [worker_turn(url="https://example.com/third", prefix="c")],
        },
        parallel_tasks=3,
    )
    job_id = service.create_plan(QUESTION)
    service.start(job_id)

    job = service.job_detail(job_id)
    assert job["status"] == "done"
    assert [s["url"] for s in job["sources"]] == [PAGE_URL, OTHER_URL, "https://example.com/third"]
    assert job["usage"]["model_calls"] == 5


def test_restart_marks_running_jobs_as_interrupted(make_service, db) -> None:
    service, _ = make_service([plan_message(["Q one?"])])
    job_id = service.create_plan(QUESTION)
    db.set_status(job_id, "researching")

    assert db.fail_interrupted_jobs() == 1
    job = db.get_job(job_id)
    assert job["status"] == "failed"
    assert "restarted" in job["error"]


def test_map_parallel_keeps_order_respects_the_limit_and_reraises() -> None:
    import threading
    import time

    from app.research import map_parallel

    running = 0
    peak = 0
    lock = threading.Lock()

    def slow_square(n: int) -> int:
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.02)
        with lock:
            running -= 1
        return n * n

    assert map_parallel(slow_square, [3, 1, 2, 4], max_workers=2) == [9, 1, 4, 16]
    assert peak <= 2

    def boom(n: int) -> int:
        raise ValueError(f"bad {n}")

    with pytest.raises(ValueError):
        map_parallel(boom, [1], max_workers=1)


def test_daemon_executor_runs_jobs_in_the_background() -> None:
    import threading

    from app.research import DaemonExecutor

    done = threading.Event()
    seen: list[bool] = []
    DaemonExecutor(max_workers=1).submit(lambda: (seen.append(threading.current_thread().daemon), done.set()))
    assert done.wait(5)
    assert seen == [True]
