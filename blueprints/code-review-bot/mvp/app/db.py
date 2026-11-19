"""SQLite storage for finished reviews and their comments.

Uses only the Python standard library. Each call opens its own short-lived
connection, which is simple and safe with FastAPI's thread pool. Only the
redacted diff is stored, never the original text.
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

from .reviewer import ReviewResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    id                  TEXT PRIMARY KEY,
    title               TEXT NOT NULL,
    created_at          TEXT NOT NULL,
    model               TEXT NOT NULL,
    verdict             TEXT NOT NULL CHECK (verdict IN ('changes_requested', 'commented', 'no_issues_found')),
    summary             TEXT NOT NULL,
    diff_text           TEXT NOT NULL,  -- redacted
    files_reviewed_json TEXT NOT NULL,
    files_skipped_json  TEXT NOT NULL,
    filtered_json       TEXT NOT NULL,
    input_tokens        INTEGER NOT NULL,
    output_tokens       INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS review_comments (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id  TEXT NOT NULL REFERENCES reviews(id),
    position   INTEGER NOT NULL,
    path       TEXT NOT NULL,
    line       INTEGER NOT NULL,
    severity   TEXT NOT NULL CHECK (severity IN ('high', 'medium', 'low')),
    category   TEXT NOT NULL,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL,
    suggestion TEXT NOT NULL,
    origin     TEXT NOT NULL CHECK (origin IN ('model', 'secret_scan'))
);
CREATE INDEX IF NOT EXISTS idx_comments_review ON review_comments(review_id, position);
"""


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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

    def save_review(self, result: ReviewResult, *, title: str) -> str:
        """Store a finished review and its comments in one transaction."""
        review_id = f"rev_{uuid.uuid4().hex[:12]}"
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO reviews VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    review_id,
                    title.strip(),
                    utcnow_iso(),
                    result.model,
                    result.verdict,
                    result.summary,
                    result.redacted_diff,
                    json.dumps(result.files_reviewed),
                    json.dumps(result.files_skipped),
                    json.dumps(result.filtered),
                    result.usage.get("input_tokens", 0),
                    result.usage.get("output_tokens", 0),
                ),
            )
            conn.executemany(
                "INSERT INTO review_comments (review_id, position, path, line, severity, category, title, body, "
                "suggestion, origin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (review_id, i, c.path, c.line, c.severity, c.category, c.title, c.body, c.suggestion, c.origin)
                    for i, c in enumerate(result.comments)
                ],
            )
        return review_id

    def get_review(self, review_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
            if row is None:
                return None
            comments = conn.execute(
                "SELECT path, line, severity, category, title, body, suggestion, origin "
                "FROM review_comments WHERE review_id = ? ORDER BY position",
                (review_id,),
            ).fetchall()
        return {
            "id": row["id"],
            "title": row["title"],
            "created_at": row["created_at"],
            "model": row["model"],
            "verdict": row["verdict"],
            "summary": row["summary"],
            "diff_text": row["diff_text"],
            "files_reviewed": json.loads(row["files_reviewed_json"]),
            "files_skipped": json.loads(row["files_skipped_json"]),
            "filtered": json.loads(row["filtered_json"]),
            "usage": {"input_tokens": row["input_tokens"], "output_tokens": row["output_tokens"]},
            "comments": [dict(c) for c in comments],
        }

    def list_reviews(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT r.id, r.title, r.created_at, r.verdict, "
                "(SELECT COUNT(*) FROM review_comments c WHERE c.review_id = r.id) AS comment_count "
                "FROM reviews r ORDER BY r.created_at DESC, r.rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]
