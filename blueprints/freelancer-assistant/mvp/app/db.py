"""SQLite storage: the freelancer's profile, the jobs they looked at, and follow-up reminders.

Uses only the Python standard library. Each call opens its own short-lived
connection, which is simple and safe with the background job thread.
The production design uses PostgreSQL with one profile per user (see ../04-data-model.md).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
-- The MVP has one user, so one profile row. Stored as JSON: it is always read and written whole.
CREATE TABLE IF NOT EXISTS profile (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    data_json  TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id                  TEXT PRIMARY KEY,
    post_text           TEXT NOT NULL,
    platform            TEXT NOT NULL DEFAULT '',
    url                 TEXT NOT NULL DEFAULT '',
    client_timezone     TEXT NOT NULL DEFAULT '',
    title               TEXT NOT NULL DEFAULT '',
    -- Processing: has the AI finished reading the post?
    status              TEXT NOT NULL CHECK (status IN ('queued', 'analyzing', 'ready', 'failed')),
    -- The freelancer's pipeline: did they apply, and what happened?
    stage               TEXT NOT NULL DEFAULT 'new'
                        CHECK (stage IN ('new', 'sent', 'replied', 'won', 'lost', 'skipped')),
    profile_json        TEXT,             -- the profile the analysis used (its K/P/A IDs)
    analysis_json       TEXT,             -- the checked analysis: every claim marked verified or not
    fit_score           INTEGER CHECK (fit_score BETWEEN 0 AND 100),
    fit_label           TEXT CHECK (fit_label IN ('avoid', 'weak', 'possible', 'strong')),
    proposal_ai         TEXT,             -- the AI's draft, never changed, for evals
    proposal_text       TEXT,             -- the freelancer's version
    proposal_flags_json TEXT NOT NULL DEFAULT '[]',
    proposal_edited     INTEGER NOT NULL DEFAULT 0 CHECK (proposal_edited IN (0, 1)),
    sent_on             TEXT,             -- YYYY-MM-DD, set when the freelancer marks it sent
    usage_json          TEXT NOT NULL DEFAULT '{}',
    error               TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at);

CREATE TABLE IF NOT EXISTS follow_ups (
    job_id           TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    number           INTEGER NOT NULL,    -- 1, 2, 3
    due_on           TEXT NOT NULL,       -- YYYY-MM-DD
    status           TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'done', 'skipped', 'cancelled')),
    draft_text       TEXT NOT NULL DEFAULT '',
    draft_flags_json TEXT NOT NULL DEFAULT '[]',
    done_on          TEXT,
    PRIMARY KEY (job_id, number)
);
CREATE INDEX IF NOT EXISTS idx_follow_ups_due ON follow_ups(status, due_on);
"""

RUNNING = ("queued", "analyzing")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _job(row: sqlite3.Row) -> dict[str, Any]:
    job = dict(row)
    for key in ("profile_json", "analysis_json"):
        raw = job.pop(key)
        job[key.removesuffix("_json")] = json.loads(raw) if raw else None
    job["proposal_flags"] = json.loads(job.pop("proposal_flags_json"))
    job["usage"] = json.loads(job.pop("usage_json"))
    job["proposal_edited"] = bool(job["proposal_edited"])
    return job


def _follow_up(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["draft_flags"] = json.loads(item.pop("draft_flags_json"))
    return item


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open a connection, commit on success (rollback on error), always close."""
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def fail_interrupted(self) -> int:
        """At startup: analyses that were running when the server stopped can't still be running."""
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE jobs SET status = 'failed', updated_at = ?, error = "
                f"'Interrupted: the server stopped before this finished. Press Retry.' "
                f"WHERE status IN ({','.join('?' * len(RUNNING))})",
                (now(), *RUNNING),
            )
        return cur.rowcount

    # ---------- profile ----------

    def get_profile(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT data_json FROM profile WHERE id = 1").fetchone()
        return json.loads(row["data_json"]) if row else None

    def save_profile(self, data: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO profile (id, data_json, updated_at) VALUES (1, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET data_json = excluded.data_json, updated_at = excluded.updated_at",
                (json.dumps(data), now()),
            )

    # ---------- jobs ----------

    def create_job(self, *, post_text: str, platform: str, url: str, client_timezone: str) -> str:
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        stamp = now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO jobs (id, post_text, platform, url, client_timezone, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'queued', ?, ?)",
                (job_id, post_text, platform, url, client_timezone, stamp, stamp),
            )
        return job_id

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _job(row) if row else None

    def list_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT j.id, j.title, j.platform, j.status, j.stage, j.fit_score, j.fit_label, j.sent_on, "
                "j.created_at, (SELECT MIN(f.due_on) FROM follow_ups f WHERE f.job_id = j.id "
                "AND f.status = 'pending') AS next_follow_up FROM jobs j "
                "ORDER BY j.created_at DESC, j.rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_status(self, job_id: str, status: str, error: str | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, error = ?, updated_at = ? WHERE id = ?",
                (status, error, now(), job_id),
            )

    def start_analysis(self, job_id: str, profile: dict[str, Any]) -> None:
        """Record which profile this analysis uses: its IDs (K1, P1, A1) only make sense with it."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'analyzing', profile_json = ?, error = NULL, updated_at = ? WHERE id = ?",
                (json.dumps(profile), now(), job_id),
            )

    def requeue_failed(self, job_id: str) -> bool:
        """failed -> queued. False if the job isn't in the failed state."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = 'queued', error = NULL, updated_at = ? WHERE id = ? AND status = 'failed'",
                (now(), job_id),
            )
        return cur.rowcount == 1

    def add_usage(self, job_id: str, usage: dict[str, Any]) -> None:
        from .llm import Usage  # local import keeps db.py free of the SDK at import time

        with self._connect() as conn:
            row = conn.execute("SELECT usage_json FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return
            total = Usage.from_dict(json.loads(row["usage_json"]))
            total.merge(Usage.from_dict(usage))
            conn.execute("UPDATE jobs SET usage_json = ? WHERE id = ?", (json.dumps(total.to_dict()), job_id))

    def save_analysis(
        self,
        job_id: str,
        *,
        title: str,
        analysis: dict[str, Any],
        score: int,
        label: str,
        proposal: str,
        flags: list[dict[str, Any]],
    ) -> None:
        """Store the checked analysis and the AI's draft, and open the job for the freelancer, in one step."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET title = ?, analysis_json = ?, fit_score = ?, fit_label = ?, proposal_ai = ?, "
                "proposal_text = ?, proposal_flags_json = ?, proposal_edited = 0, status = 'ready', error = NULL, "
                "updated_at = ? WHERE id = ?",
                (title, json.dumps(analysis), score, label, proposal, proposal, json.dumps(flags), now(), job_id),
            )

    def update_proposal(self, job_id: str, text: str, flags: list[dict[str, Any]]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET proposal_text = ?, proposal_flags_json = ?, "
                "proposal_edited = CASE WHEN proposal_ai = ? THEN 0 ELSE 1 END, updated_at = ? WHERE id = ?",
                (text, json.dumps(flags), text, now(), job_id),
            )

    def mark_sent(self, job_id: str, sent_on: date, due_dates: list[date]) -> bool:
        """new -> sent, and schedule the reminders, in one transaction. False if the job wasn't 'new'."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE jobs SET stage = 'sent', sent_on = ?, updated_at = ? "
                "WHERE id = ? AND stage = 'new' AND status = 'ready'",
                (sent_on.isoformat(), now(), job_id),
            )
            if cur.rowcount != 1:
                return False
            conn.executemany(
                "INSERT INTO follow_ups (job_id, number, due_on) VALUES (?, ?, ?)",
                [(job_id, i, due.isoformat()) for i, due in enumerate(due_dates, start=1)],
            )
        return True

    def set_stage(self, job_id: str, old: str, new: str) -> bool:
        """Move a job along the pipeline. Leaving 'sent' cancels the reminders still pending."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE jobs SET stage = ?, updated_at = ? WHERE id = ? AND stage = ?",
                (new, now(), job_id, old),
            )
            if cur.rowcount != 1:
                return False
            if new != "sent":
                conn.execute(
                    "UPDATE follow_ups SET status = 'cancelled' WHERE job_id = ? AND status = 'pending'", (job_id,)
                )
        return True

    def delete_job(self, job_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        return cur.rowcount == 1

    # ---------- follow-ups ----------

    def list_follow_ups(self, job_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM follow_ups WHERE job_id = ? ORDER BY number", (job_id,)
            ).fetchall()
        return [_follow_up(r) for r in rows]

    def get_follow_up(self, job_id: str, number: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM follow_ups WHERE job_id = ? AND number = ?", (job_id, number)
            ).fetchone()
        return _follow_up(row) if row else None

    def save_follow_up_draft(self, job_id: str, number: int, text: str, flags: list[dict[str, Any]]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE follow_ups SET draft_text = ?, draft_flags_json = ? WHERE job_id = ? AND number = ?",
                (text, json.dumps(flags), job_id, number),
            )

    def close_follow_up(self, job_id: str, number: int, status: str, done_on: date) -> bool:
        """pending -> done or skipped."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE follow_ups SET status = ?, done_on = ? WHERE job_id = ? AND number = ? AND status = 'pending'",
                (status, done_on.isoformat(), job_id, number),
            )
        return cur.rowcount == 1

    def due_follow_ups(self, today: date) -> list[dict[str, Any]]:
        """Reminders due today or overdue, for jobs still waiting for a reply."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT f.job_id, f.number, f.due_on, j.title, j.platform, j.sent_on, "
                "(SELECT COUNT(*) FROM follow_ups t WHERE t.job_id = f.job_id) AS total "
                "FROM follow_ups f JOIN jobs j ON j.id = f.job_id "
                "WHERE f.status = 'pending' AND f.due_on <= ? AND j.stage = 'sent' ORDER BY f.due_on, j.title",
                (today.isoformat(),),
            ).fetchall()
        return [dict(r) for r in rows]
