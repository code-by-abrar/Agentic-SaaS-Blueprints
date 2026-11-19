"""The orchestrator: plan -> human approval -> parallel research workers -> evidence -> writer.

    create_plan(question)        planner call, job waits for approval (nothing searched yet)
    start(job_id, sub_questions) the user approved (and maybe edited) the plan; job is queued
    _run(job_id)                 background: one worker per sub-question, in parallel;
                                 evidence checks; numbered sources; writer; report saved

Rules enforced here, in code:
- No web search happens before a person approves the plan.
- No report is written without checked evidence. If every worker comes back
  empty, the job fails with a clear message instead of a report from memory.
- One failed worker doesn't sink the job; the report says which part is missing.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import Executor
from datetime import date
from typing import Any

from .config import Settings
from .db import Database
from .evidence import VerifiedFinding, build_sources
from .llm import AgentError, Usage, describe_api_error
from .planner import Planner, SubQuestion, clean_sub_questions
from .worker import ResearchWorker, WorkerResult
from .writer import TaskNotes, Writer

logger = logging.getLogger("research")

MIN_SUBQUESTION_CHARS = 5
MAX_SUBQUESTION_CHARS = 500


class InlineExecutor(Executor):
    """Runs submitted work immediately in the calling thread. Used by the tests."""

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        fn(*args, **kwargs)
        return None


class DaemonExecutor(Executor):
    """Runs each submitted job on its own daemon thread, at most `max_workers` at a time.

    Daemon threads don't keep the process alive, so stopping or reloading the
    server never waits minutes for a research job to finish. A job cut off this
    way is marked failed the next time the server starts.
    """

    def __init__(self, max_workers: int):
        self._slots = threading.BoundedSemaphore(max_workers)

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        def run() -> None:
            with self._slots:
                fn(*args, **kwargs)

        threading.Thread(target=run, daemon=True, name="research-job").start()
        return None


def map_parallel(fn: Callable[[Any], Any], items: list[Any], max_workers: int) -> list[Any]:
    """fn(item) for every item, up to `max_workers` at once, on daemon threads. Results keep the input order."""
    results: list[Any] = [None] * len(items)
    errors: list[BaseException] = []
    slots = threading.BoundedSemaphore(max_workers)

    def run(index: int, item: Any) -> None:
        with slots:
            try:
                results[index] = fn(item)
            except BaseException as exc:  # noqa: BLE001 - re-raised in the calling thread below
                errors.append(exc)

    threads = [threading.Thread(target=run, args=(i, item), daemon=True) for i, item in enumerate(items)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if errors:
        raise errors[0]
    return results


class ResearchService:
    def __init__(
        self,
        client: Any,
        settings: Settings,
        db: Database,
        *,
        executor: Executor | None = None,
        today: Callable[[], str] | None = None,
    ):
        self.settings = settings
        self.db = db
        self.planner = Planner(client, settings)
        self.worker = ResearchWorker(client, settings)
        self.writer = Writer(client, settings)
        # One research job runs at a time; others wait for their turn.
        self.executor = executor or DaemonExecutor(max_workers=1)
        self.today = today or (lambda: date.today().isoformat())
        self._usage_lock = threading.Lock()

    # ---------- step 1: plan ----------

    def create_plan(self, question: str) -> str:
        plan, usage = self.planner.plan(question, self.today())
        job_id = self.db.create_job(
            question, plan.title, plan.assumptions, [(s.question, s.why) for s in plan.sub_questions]
        )
        self.db.set_usage(job_id, usage.to_dict())
        self.db.add_event(job_id, f"Plan ready with {len(plan.sub_questions)} sub-questions. Waiting for approval.")
        return job_id

    # ---------- step 2: approve ----------

    def validate_sub_questions(self, questions: list[str]) -> list[SubQuestion]:
        for q in questions:
            if not MIN_SUBQUESTION_CHARS <= len(q.strip()) <= MAX_SUBQUESTION_CHARS:
                raise AgentError(
                    "invalid_plan",
                    f"Each sub-question needs {MIN_SUBQUESTION_CHARS} to {MAX_SUBQUESTION_CHARS} characters.",
                    422,
                )
        cleaned = clean_sub_questions([SubQuestion(q, "") for q in questions], limit=len(questions) or 1)
        if not cleaned:
            raise AgentError("invalid_plan", "The plan needs at least one sub-question.", 422)
        if len(cleaned) > self.settings.max_subquestions:
            raise AgentError(
                "invalid_plan", f"At most {self.settings.max_subquestions} sub-questions (DR_MAX_SUBQUESTIONS).", 422
            )
        return cleaned

    def start(self, job_id: str, sub_questions: list[str] | None = None) -> None:
        replacement = None
        if sub_questions is not None:
            existing = {t["question"]: t["why"] for t in self.db.list_tasks(job_id)}
            replacement = [(s.question, existing.get(s.question, "")) for s in self.validate_sub_questions(sub_questions)]
        if not self.db.approve_job(job_id, replacement):
            raise AgentError("not_waiting", "This research has already started or finished.", 409)
        self.db.add_event(job_id, "Plan approved. Research queued.")
        self.executor.submit(self._run_safely, job_id)

    # ---------- step 3: research and write (background) ----------

    def _run_safely(self, job_id: str) -> None:
        try:
            self._run(job_id)
        except AgentError as exc:
            self._fail(job_id, exc.message)
        except Exception as exc:  # noqa: BLE001 - a background job must always end in a final state
            described = describe_api_error(exc)
            if described is None:
                logger.exception("Research job %s crashed", job_id)
                self._fail(job_id, "Unexpected error. See the server log.")
            else:
                self._fail(job_id, described[1])

    def _fail(self, job_id: str, message: str) -> None:
        self.db.set_status(job_id, "failed", error=message)
        self.db.add_event(job_id, f"Failed: {message}")

    def _add_usage(self, job_id: str, usage: Usage) -> None:
        with self._usage_lock:  # workers finish in parallel
            job = self.db.get_job(job_id) or {}
            total = Usage.from_dict(job.get("usage") or {})
            total.merge(usage)
            self.db.set_usage(job_id, total.to_dict())

    def _research_task(self, job: dict[str, Any], task: dict[str, Any], all_tasks: list[dict[str, Any]]) -> WorkerResult:
        job_id = job["id"]
        n = task["position"] + 1
        self.db.start_task(task["id"])
        self.db.add_event(job_id, f"[{n}] Researching: {task['question']}")
        others = [t["question"] for t in all_tasks if t["id"] != task["id"]]
        try:
            result = self.worker.research(
                job["question"], task["question"], others, self.today(),
                on_event=lambda msg: self.db.add_event(job_id, f"[{n}] {msg}"),
            )
        except Exception as exc:  # noqa: BLE001 - one worker failing must not stop the others
            described = describe_api_error(exc)
            if described is None:
                logger.exception("Worker for task %s crashed", task["id"])
            result = WorkerResult(status="failed", error=described[1] if described else "Unexpected error.")

        self._add_usage(job_id, result.usage)
        self.db.finish_task(
            task["id"], status=result.status, summary=result.summary, gaps=result.gaps,
            stats=result.stats, error=result.error, transcript=result.transcript,
        )
        if result.status == "done":
            dropped = sum(result.stats.get("dropped", {}).values())
            self.db.add_event(
                job_id,
                f"[{n}] Done: {len(result.findings)} checked findings from {result.stats.get('pages_read', 0)} pages"
                + (f" ({dropped} dropped by the evidence check)" if dropped else ""),
            )
        else:
            self.db.add_event(job_id, f"[{n}] Failed: {result.error}")
        return result

    def _run(self, job_id: str) -> None:
        job = self.db.get_job(job_id)
        if job is None:
            return
        tasks = self.db.list_tasks(job_id)
        self.db.set_status(job_id, "researching")
        self.db.add_event(job_id, f"Researching {len(tasks)} sub-questions, up to {self.settings.parallel_tasks} at a time.")

        results: list[WorkerResult] = map_parallel(
            lambda task: self._research_task(job, task, tasks), tasks, self.settings.parallel_tasks
        )

        findings_by_task: dict[int, list[VerifiedFinding]] = {
            task["id"]: result.findings for task, result in zip(tasks, results)
        }
        sources = build_sources([findings_by_task[t["id"]] for t in tasks])
        if not sources:
            # Policy: no evidence, no report. A report written from memory would look just as confident.
            raise AgentError(
                "no_evidence",
                "No usable evidence was found, so no report was written. Try a broader question, "
                "different sub-questions, or check that web search is enabled for your API key.",
            )
        self.db.save_evidence(job_id, sources, findings_by_task)

        warnings = []
        failed = [t["question"] for t, r in zip(tasks, results) if r.status != "done"]
        if failed:
            warnings.append(f"{len(failed)} of {len(tasks)} sub-questions could not be researched: " + "; ".join(failed))
        self.db.set_warnings(job_id, warnings)

        self.db.set_status(job_id, "writing")
        self.db.add_event(job_id, f"Writing the report from {len(sources)} sources.")
        notes = [
            TaskNotes(sub_question=t["question"], status=r.status, summary=r.summary, gaps=r.gaps)
            for t, r in zip(tasks, results)
        ]
        report, usage = self.writer.write(job["question"], job["title"], job["assumptions"], notes, sources, self.today())
        self._add_usage(job_id, usage)
        self.db.save_report(
            job_id,
            report.markdown,
            {
                "full_markdown": report.full_markdown,
                "citations": [c.__dict__ for c in report.citations],
                "coverage": report.coverage,
            },
            warnings + report.warnings,
        )
        self.db.add_event(
            job_id,
            f"Report ready: {report.coverage['cited_statements']} of {report.coverage['statements']} statements cited.",
        )

    # ---------- reading ----------

    def job_detail(self, job_id: str) -> dict[str, Any] | None:
        job = self.db.get_job(job_id)
        if job is None:
            return None
        report = job.pop("report")
        markdown = job.pop("report_md")
        job["report"] = None if report is None else {"markdown": markdown, **report}
        job["tasks"] = self.db.list_tasks(job_id)
        job["sources"] = self.db.list_sources(job_id)
        job["events"] = self.db.list_events(job_id)
        job["budget"] = {
            "max_subquestions": self.settings.max_subquestions,
            "max_searches_per_task": self.settings.max_searches_per_task,
            "max_fetches_per_task": self.settings.max_fetches_per_task,
        }
        return job
