"""SQLite storage: research jobs, their sub-question tasks, sources, checked findings and a progress log.

Uses only the Python standard library. Each call opens its own short-lived
connection, which is simple and safe with the worker threads.
The production design uses PostgreSQL (see ../04-data-model.md).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .evidence import Source, VerifiedFinding, normalize_url

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id            TEXT PRIMARY KEY,
    question      TEXT NOT NULL,
    title         TEXT NOT NULL,
    assumptions   TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL CHECK (status IN
                    ('awaiting_approval', 'queued', 'researching', 'writing', 'done', 'failed')),
    report_md     TEXT,              -- report body with [n] markers
    report_json   TEXT,              -- citations, coverage, downloadable Markdown
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error         TEXT,
    usage_json    TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- One row per sub-question. The user can edit them until the job starts.
CREATE TABLE IF NOT EXISTS tasks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id          TEXT NOT NULL REFERENCES jobs(id),
    position        INTEGER NOT NULL,
    question        TEXT NOT NULL,
    why             TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'done', 'failed')),
    summary         TEXT NOT NULL DEFAULT '',
    gaps            TEXT NOT NULL DEFAULT '',
    stats_json      TEXT NOT NULL DEFAULT '{}',
    error           TEXT,
    transcript_json TEXT,            -- the worker's full conversation, for debugging and evals
    UNIQUE (job_id, position)
);

-- One row per web page used as evidence, numbered as in the report.
CREATE TABLE IF NOT EXISTS sources (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    number INTEGER NOT NULL,
    url    TEXT NOT NULL,
    title  TEXT NOT NULL,
    UNIQUE (job_id, number)
);

-- Only findings that passed the evidence checks are stored.
CREATE TABLE IF NOT EXISTS findings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id        TEXT NOT NULL REFERENCES jobs(id),
    task_id       INTEGER NOT NULL REFERENCES tasks(id),
    source_id     INTEGER NOT NULL REFERENCES sources(id),
    claim         TEXT NOT NULL,
    quote         TEXT NOT NULL,
    quote_checked INTEGER NOT NULL CHECK (quote_checked IN (0, 1))
);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id     TEXT NOT NULL REFERENCES jobs(id),
    message    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_job ON events(job_id, id);
CREATE INDEX IF NOT EXISTS idx_findings_job ON findings(job_id);
"""

RUNNING_STATUSES = ("queued", "researching", "writing")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open a connection, commit on success (rollback on error), always close."""
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    # ---------- setup ----------

    def init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")  # readers don't wait for the worker threads' writes
            conn.executescript(SCHEMA)

    def fail_interrupted_jobs(self) -> int:
        """Jobs that were running when the server stopped can't resume. Mark them failed."""
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE jobs SET status = 'failed', error = 'Interrupted: the server restarted during research.', "
                f"updated_at = ? WHERE status IN ({','.join('?' * len(RUNNING_STATUSES))})",
                (_now(), *RUNNING_STATUSES),
            )
            return cur.rowcount

    # ---------- jobs ----------

    def create_job(self, question: str, title: str, assumptions: str, sub_questions: list[tuple[str, str]]) -> str:
        job_id = f"job_{uuid.uuid4().hex[:16]}"
        now = _now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO jobs (id, question, title, assumptions, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'awaiting_approval', ?, ?)",
                (job_id, question, title, assumptions, now, now),
            )
            conn.executemany(
                "INSERT INTO tasks (job_id, position, question, why) VALUES (?, ?, ?, ?)",
                [(job_id, i, q, why) for i, (q, why) in enumerate(sub_questions)],
            )
        return job_id

    def approve_job(self, job_id: str, sub_questions: list[tuple[str, str]] | None) -> bool:
        """Move a job from 'awaiting_approval' to 'queued', optionally replacing its sub-questions.

        Returns False if the job was not waiting for approval (e.g. a double click).
        The status check and the update happen in one statement, so two requests
        can't both start the same job.
        """
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = 'queued', updated_at = ? WHERE id = ? AND status = 'awaiting_approval'",
                (_now(), job_id),
            )
            if cur.rowcount != 1:
                return False
            if sub_questions is not None:
                conn.execute("DELETE FROM tasks WHERE job_id = ?", (job_id,))
                conn.executemany(
                    "INSERT INTO tasks (job_id, position, question, why) VALUES (?, ?, ?, ?)",
                    [(job_id, i, q, why) for i, (q, why) in enumerate(sub_questions)],
                )
        return True

    def set_status(self, job_id: str, status: str, error: str | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, error = COALESCE(?, error), updated_at = ? WHERE id = ?",
                (status, error, _now(), job_id),
            )

    def set_usage(self, job_id: str, usage: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE jobs SET usage_json = ? WHERE id = ?", (json.dumps(usage), job_id))

    def set_warnings(self, job_id: str, warnings: list[str]) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE jobs SET warnings_json = ? WHERE id = ?", (json.dumps(warnings), job_id))

    def save_report(self, job_id: str, markdown: str, report: dict[str, Any], warnings: list[str]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'done', report_md = ?, report_json = ?, warnings_json = ?, updated_at = ? "
                "WHERE id = ?",
                (markdown, json.dumps(report), json.dumps(warnings), _now(), job_id),
            )

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        job = dict(row)
        job["warnings"] = json.loads(job.pop("warnings_json"))
        job["usage"] = json.loads(job.pop("usage_json"))
        job["report"] = json.loads(job.pop("report_json")) if job["report_json"] else None
        return job

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, question, title, status, created_at FROM jobs ORDER BY created_at DESC, id LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------- tasks ----------

    def list_tasks(self, job_id: str, with_transcript: bool = False) -> list[dict[str, Any]]:
        columns = "*" if with_transcript else (
            "id, job_id, position, question, why, status, summary, gaps, stats_json, error"
        )
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT {columns} FROM tasks WHERE job_id = ? ORDER BY position", (job_id,)
            ).fetchall()
        tasks = []
        for row in rows:
            task = dict(row)
            task["stats"] = json.loads(task.pop("stats_json"))
            tasks.append(task)
        return tasks

    def start_task(self, task_id: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE tasks SET status = 'running' WHERE id = ?", (task_id,))

    def finish_task(
        self,
        task_id: int,
        *,
        status: str,
        summary: str,
        gaps: str,
        stats: dict[str, Any],
        error: str,
        transcript: list[dict[str, Any]],
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET status = ?, summary = ?, gaps = ?, stats_json = ?, error = ?, transcript_json = ? "
                "WHERE id = ?",
                (status, summary, gaps, json.dumps(stats), error or None, json.dumps(transcript), task_id),
            )

    # ---------- evidence ----------

    def save_evidence(
        self, job_id: str, sources: list[Source], findings_by_task: dict[int, list[VerifiedFinding]]
    ) -> None:
        """Store numbered sources and each task's checked findings in one transaction."""
        with self._connect() as conn:
            source_ids: dict[str, int] = {}
            for source in sources:
                cur = conn.execute(
                    "INSERT INTO sources (job_id, number, url, title) VALUES (?, ?, ?, ?)",
                    (job_id, source.number, source.url, source.title),
                )
                source_ids[normalize_url(source.url)] = int(cur.lastrowid)
            for task_id, findings in findings_by_task.items():
                conn.executemany(
                    "INSERT INTO findings (job_id, task_id, source_id, claim, quote, quote_checked) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    [
                        (job_id, task_id, source_ids[normalize_url(f.url)], f.claim, f.quote, int(f.quote_checked))
                        for f in findings
                    ],
                )

    def list_sources(self, job_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            sources = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, number, url, title FROM sources WHERE job_id = ? ORDER BY number", (job_id,)
                ).fetchall()
            ]
            rows = conn.execute(
                "SELECT f.source_id, f.claim, f.quote, f.quote_checked, t.position AS task_position "
                "FROM findings f JOIN tasks t ON t.id = f.task_id WHERE f.job_id = ? ORDER BY f.id",
                (job_id,),
            ).fetchall()
        by_id = {s["id"]: {**s, "findings": []} for s in sources}
        for r in rows:
            by_id[r["source_id"]]["findings"].append(
                {"claim": r["claim"], "quote": r["quote"], "quote_checked": bool(r["quote_checked"]),
                 "task_position": r["task_position"]}
            )
        return [{k: v for k, v in s.items() if k != "id"} for s in by_id.values()]

    # ---------- progress log ----------

    def add_event(self, job_id: str, message: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO events (job_id, message, created_at) VALUES (?, ?, ?)", (job_id, message[:500], _now())
            )

    def list_events(self, job_id: str, limit: int = 300) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT message, created_at FROM (SELECT * FROM events WHERE job_id = ? ORDER BY id DESC LIMIT ?) "
                "ORDER BY id",
                (job_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]
