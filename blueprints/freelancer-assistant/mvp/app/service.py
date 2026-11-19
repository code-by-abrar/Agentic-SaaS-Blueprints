"""The pipeline: profile -> job post -> analysis + fit score -> proposal edit -> sent -> follow-ups.

    save_profile()       validates and stores the freelancer's own profile (the only source of claims)
    create(...)          checks the post, stores it, queues the analysis
    _run(id)             background: one Claude call, then checks.py verifies it and scores the fit
    update_proposal()    the freelancer edits the draft; every edit is checked again
    mark_sent()          the freelancer applied (on the platform, by hand); reminders are scheduled
    set_stage()          replied, won, lost or skipped; leaving "sent" cancels pending reminders
    draft_follow_up()    a short Claude call for one reminder; checked like the proposal

Rules enforced here, in code:
- This app never sends anything. The freelancer copies the proposal and applies on the
  platform themselves; automated bidding breaks most platforms' terms and gets accounts banned.
- A proposal (or follow-up) with blocking flags (invented links, overstated years,
  placeholders, a missing required phrase, too long) can't be marked as sent.
- Reminders only exist for jobs in the "sent" stage, at most 3, on weekdays by default.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import Executor
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from .analyzer import JobAnalyzer, JobContext
from .checks import check_analysis, check_proposal, has_blocking, verified_phrases
from .config import Settings
from .db import Database
from .followups import FollowUpWriter, schedule
from .llm import AgentError, describe_api_error
from .profile import URL_RE, Profile, check_timezone, load_profile

logger = logging.getLogger("freelance")

# Allowed moves through the pipeline. new -> sent only happens through mark_sent().
STAGE_MOVES: dict[str, frozenset[str]] = {
    "new": frozenset({"skipped"}),
    "skipped": frozenset({"new"}),
    "sent": frozenset({"replied", "won", "lost"}),
    "replied": frozenset({"won", "lost"}),
    "won": frozenset(),
    "lost": frozenset(),
}
MAX_BACKDATE_DAYS = 30


class InlineExecutor(Executor):
    """Runs submitted work immediately in the calling thread. Used by the tests."""

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        fn(*args, **kwargs)
        return None


class DaemonExecutor(Executor):
    """Runs each submitted job on its own daemon thread, at most `max_workers` at a time.

    Daemon threads don't keep the process alive, so stopping or reloading the
    server never waits for an analysis. A job cut off this way is marked failed
    the next time the server starts, and can be retried.
    """

    def __init__(self, max_workers: int):
        self._slots = threading.BoundedSemaphore(max_workers)

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        def run() -> None:
            with self._slots:
                fn(*args, **kwargs)

        threading.Thread(target=run, daemon=True, name="job-analysis").start()
        return None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class FreelanceService:
    def __init__(
        self,
        client_factory: Callable[[], Any],
        settings: Settings,
        db: Database,
        *,
        executor: Executor | None = None,
        clock: Callable[[], datetime] = _utc_now,
    ):
        self.settings = settings
        self.db = db
        self._client_factory = client_factory
        self._client: Any = None
        self._clock = clock
        # Analyses wait on the network, not the CPU, so two can run side by side.
        self.executor = executor or DaemonExecutor(max_workers=2)

    def client(self) -> Any:
        # Created on first use, so the profile can be filled in before an API key is set.
        if self._client is None:
            self._client = self._client_factory()
        return self._client

    # ---------- profile ----------

    def profile(self) -> Profile | None:
        data = self.db.get_profile()
        if data is None:
            return None
        try:
            return load_profile(data)
        except ValidationError:
            raise AgentError("bad_profile", "The saved profile is no longer valid. Open it and save it again.", 409) from None

    def require_profile(self) -> Profile:
        profile = self.profile()
        if profile is None:
            raise AgentError("no_profile", "Save your profile first: the assistant only claims what it says.", 409)
        return profile

    def save_profile(self, profile: Profile) -> dict[str, Any]:
        data = profile.model_dump()
        self.db.save_profile(data)
        return data

    def today(self) -> date:
        """The freelancer's own date, in their time zone (a server in UTC is 5 hours behind Pakistan)."""
        profile = self.profile()
        tz = ZoneInfo(profile.timezone) if profile else timezone.utc
        return self._clock().astimezone(tz).date()

    # ---------- step 1: a job post ----------

    def create(self, *, post_text: str, platform: str, url: str, client_timezone: str) -> str:
        self.require_profile()
        post = post_text.strip()
        if not post:
            raise AgentError("empty_post", "Paste the job post first.", 422)
        if len(post) > self.settings.max_post_chars:
            raise AgentError(
                "too_long",
                f"The post has {len(post):,} characters; the limit is {self.settings.max_post_chars:,} "
                "(FREELANCE_MAX_POST_CHARS).",
                422,
            )
        url = url.strip()
        if url and not URL_RE.match(url):
            raise AgentError("bad_url", "The job link must start with http:// or https://.", 422)
        client_timezone = client_timezone.strip()
        if client_timezone:
            try:
                check_timezone(client_timezone)
            except ValueError as exc:
                raise AgentError("bad_timezone", str(exc), 422) from None
        job_id = self.db.create_job(
            post_text=post, platform=" ".join(platform.split())[:40], url=url, client_timezone=client_timezone
        )
        self.executor.submit(self._run_safely, job_id)
        return job_id

    # ---------- step 2: background analysis ----------

    def _run_safely(self, job_id: str) -> None:
        try:
            self._run(job_id)
        except AgentError as exc:
            if exc.usage is not None:
                self.db.add_usage(job_id, exc.usage.to_dict())
            self.db.set_status(job_id, "failed", error=exc.message)
        except Exception as exc:  # noqa: BLE001 - a background job must always end in a final state
            described = describe_api_error(exc)
            if described is None:
                logger.exception("Job analysis %s crashed", job_id)
            self.db.set_status(job_id, "failed", error=described[1] if described else "Unexpected error. See the server log.")

    def _run(self, job_id: str) -> None:
        job = self.db.get_job(job_id)
        if job is None:
            return
        profile = self.require_profile()
        self.db.start_analysis(job_id, profile.model_dump())
        today = self.today()
        context = JobContext(platform=job["platform"], client_timezone=job["client_timezone"], today=today)
        raw, usage = JobAnalyzer(self.client(), self.settings).analyze(job["post_text"], profile, context)
        self.db.add_usage(job_id, usage.to_dict())

        checked = check_analysis(
            raw,
            post=job["post_text"],
            profile=profile,
            client_timezone=job["client_timezone"],
            today=today,
            max_proposal_chars=self.settings.max_proposal_chars,
        )
        self.db.save_analysis(
            job_id,
            title=checked.analysis["job_title"],
            analysis=checked.analysis,
            score=checked.score,
            label=checked.label,
            proposal=checked.proposal,
            flags=checked.proposal_flags,
        )

    def retry(self, job_id: str) -> None:
        job = self._job(job_id)
        if job["status"] != "failed" or not self.db.requeue_failed(job_id):
            raise AgentError("not_failed", "Only a failed analysis can be retried.", 409)
        self.executor.submit(self._run_safely, job_id)

    # ---------- step 3: the freelancer edits the proposal ----------

    def _job(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_job(job_id)
        if job is None:
            raise AgentError("not_found", "Unknown job", 404)
        return job

    def _editable(self, job_id: str) -> dict[str, Any]:
        job = self._job(job_id)
        if job["status"] != "ready":
            raise AgentError("not_ready", "The analysis isn't ready yet.", 409)
        if job["stage"] != "new":
            raise AgentError("already_sent", "This proposal was already sent or skipped; it can't change now.", 409)
        return job

    def update_proposal(self, job_id: str, text: str) -> dict[str, Any]:
        job = self._editable(job_id)
        text = text.strip()
        # Checked against the CURRENT profile: if the freelancer added a missing link to
        # their profile, the proposal may now use it.
        flags = check_proposal(
            text, self.require_profile(), verified_phrases(job["analysis"]), self.settings.max_proposal_chars
        )
        self.db.update_proposal(job_id, text, flags)
        return self.detail(job_id)  # type: ignore[return-value]

    def mark_sent(self, job_id: str, sent_on: date | None) -> dict[str, Any]:
        job = self._editable(job_id)
        if has_blocking(job["proposal_flags"]):
            raise AgentError("blocking_flags", "Fix the problems marked in the proposal before marking it sent.", 409)
        today = self.today()
        day = sent_on or today
        if day > today:
            raise AgentError("bad_date", "The sent date can't be in the future.", 422)
        if day < today - timedelta(days=MAX_BACKDATE_DAYS):
            raise AgentError("bad_date", f"The sent date can be at most {MAX_BACKDATE_DAYS} days ago.", 422)
        dates = schedule(day, self.settings.follow_up_days, self.settings.skip_weekends)
        if not self.db.mark_sent(job_id, day, dates):
            raise AgentError("already_sent", "This proposal was already sent or skipped.", 409)
        return self.detail(job_id)  # type: ignore[return-value]

    def set_stage(self, job_id: str, stage: str) -> dict[str, Any]:
        job = self._job(job_id)
        if job["status"] != "ready":
            raise AgentError("not_ready", "The analysis isn't ready yet.", 409)
        current = job["stage"]
        if stage == "sent":
            raise AgentError("use_mark_sent", "Use 'Mark as sent' so the proposal is checked and reminders are set.", 422)
        if stage not in STAGE_MOVES.get(current, frozenset()):
            raise AgentError("bad_stage", f"A job can't move from '{current}' to '{stage}'.", 409)
        if not self.db.set_stage(job_id, current, stage):
            raise AgentError("bad_stage", "The job changed while you were editing it. Reload and try again.", 409)
        return self.detail(job_id)  # type: ignore[return-value]

    # ---------- step 4: follow-ups ----------

    def _pending_follow_up(self, job_id: str, number: int) -> tuple[dict[str, Any], dict[str, Any]]:
        job = self._job(job_id)
        follow_up = self.db.get_follow_up(job_id, number)
        if follow_up is None:
            raise AgentError("not_found", "Unknown follow-up", 404)
        if job["stage"] != "sent" or follow_up["status"] != "pending":
            raise AgentError("not_pending", "This follow-up is no longer open.", 409)
        return job, follow_up

    def draft_follow_up(self, job_id: str, number: int) -> dict[str, Any]:
        job, _ = self._pending_follow_up(job_id, number)
        profile = self.require_profile()
        total = len(self.db.list_follow_ups(job_id))
        writer = FollowUpWriter(self.client(), self.settings)
        try:
            text, usage = writer.write(
                number=number,
                total=total,
                job_title=job["title"],
                job_summary=job["analysis"]["job_summary"],
                proposal=job["proposal_text"],
                freelancer=profile.name,
                days_since=(self.today() - date.fromisoformat(job["sent_on"])).days,
            )
        except AgentError as exc:
            if exc.usage is not None:
                self.db.add_usage(job_id, exc.usage.to_dict())
            raise
        self.db.add_usage(job_id, usage.to_dict())
        flags = check_proposal(text, profile, [], self.settings.max_follow_up_chars)
        self.db.save_follow_up_draft(job_id, number, text, flags)
        return self.db.get_follow_up(job_id, number)  # type: ignore[return-value]

    def update_follow_up(self, job_id: str, number: int, *, text: str | None, status: str | None) -> dict[str, Any]:
        _, follow_up = self._pending_follow_up(job_id, number)
        if text is not None:
            text = text.strip()
            flags = check_proposal(text, self.require_profile(), [], self.settings.max_follow_up_chars) if text else []
            self.db.save_follow_up_draft(job_id, number, text, flags)
            follow_up = self.db.get_follow_up(job_id, number)  # type: ignore[assignment]
        if status is not None:
            if status not in ("done", "skipped"):
                raise AgentError("bad_status", "status must be 'done' or 'skipped'.", 422)
            if status == "done" and follow_up["draft_text"] and has_blocking(follow_up["draft_flags"]):
                raise AgentError("blocking_flags", "Fix the problems marked in the draft, or clear it, first.", 409)
            self.db.close_follow_up(job_id, number, status, self.today())
        return self.db.get_follow_up(job_id, number)  # type: ignore[return-value]

    def due_follow_ups(self) -> list[dict[str, Any]]:
        return self.db.due_follow_ups(self.today())

    # ---------- reading ----------

    def detail(self, job_id: str) -> dict[str, Any] | None:
        job = self.db.get_job(job_id)
        if job is None:
            return None
        job["follow_ups"] = self.db.list_follow_ups(job_id)
        snapshot = job.pop("profile")
        labels: dict[str, str] = {}
        if snapshot:
            try:
                used = load_profile(snapshot)
            except ValidationError:
                used = None  # saved by an older version of the app; show the IDs without names
            if used is not None:
                labels.update(used.skill_ids())
                labels.update({pid: item.title for pid, item in used.portfolio_ids().items()})
        job["evidence_labels"] = labels
        job["can_mark_sent"] = (
            job["status"] == "ready" and job["stage"] == "new" and not has_blocking(job["proposal_flags"])
        )
        return job

    def delete(self, job_id: str) -> bool:
        return self.db.delete_job(job_id)
