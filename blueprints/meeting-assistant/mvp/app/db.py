"""SQLite storage: meetings, their transcript segments and action items.

Uses only the Python standard library. Each call opens its own short-lived
connection, which is simple and safe with the background job thread.
The production design uses PostgreSQL plus object storage for audio
(see ../04-data-model.md).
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

from .transcript import Segment

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
    id               TEXT PRIMARY KEY,
    title            TEXT NOT NULL DEFAULT '',
    meeting_date     TEXT,                      -- YYYY-MM-DD, when the user gave it
    attendees_json   TEXT NOT NULL DEFAULT '[]',
    source_kind      TEXT NOT NULL CHECK (source_kind IN ('audio', 'transcript')),
    source_name      TEXT NOT NULL,             -- the uploaded file's name, for display only
    audio_path       TEXT,                      -- set until the audio file is deleted
    language         TEXT NOT NULL DEFAULT '',  -- requested ('' = detect), then what was detected
    notes_language   TEXT NOT NULL DEFAULT 'en',
    status           TEXT NOT NULL CHECK (status IN ('queued', 'transcribing', 'summarizing', 'review', 'failed')),
    progress         REAL NOT NULL DEFAULT 0,   -- 0..1 while transcribing
    duration_seconds REAL,
    notes_json       TEXT,                      -- checked summary, topics, decisions, open questions
    warnings_json    TEXT NOT NULL DEFAULT '[]',
    error            TEXT,
    usage_json       TEXT NOT NULL DEFAULT '{}',
    consent_at       TEXT NOT NULL,             -- when the uploader confirmed everyone agreed to be recorded
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
    meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    id         TEXT NOT NULL,                   -- S1, S2, ... as cited in the notes
    start_s    REAL,
    end_s      REAL,
    speaker    TEXT NOT NULL DEFAULT '',
    text       TEXT NOT NULL,
    PRIMARY KEY (meeting_id, id)
);

-- One row per action item. The AI's original proposal stays in ai_json even
-- after a reviewer edits the row, so evals can compare the two.
CREATE TABLE IF NOT EXISTS action_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id    TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
    position      INTEGER NOT NULL,
    task          TEXT NOT NULL,
    owner         TEXT NOT NULL DEFAULT '',
    due_date      TEXT NOT NULL DEFAULT '',
    due_text      TEXT NOT NULL DEFAULT '',
    segments_json TEXT NOT NULL DEFAULT '[]',
    quote         TEXT NOT NULL DEFAULT '',
    quote_checked INTEGER NOT NULL DEFAULT 0 CHECK (quote_checked IN (0, 1)),
    flags_json    TEXT NOT NULL DEFAULT '[]',
    status        TEXT NOT NULL DEFAULT 'needs_review' CHECK (status IN ('needs_review', 'accepted', 'rejected')),
    source        TEXT NOT NULL DEFAULT 'ai' CHECK (source IN ('ai', 'reviewer')),
    ai_json       TEXT,
    edited        INTEGER NOT NULL DEFAULT 0 CHECK (edited IN (0, 1)),
    reviewed_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_meeting ON action_items(meeting_id, position);
CREATE INDEX IF NOT EXISTS idx_meetings_created ON meetings(created_at);
"""

RUNNING = ("queued", "transcribing", "summarizing")
ITEM_FIELDS = ("task", "owner", "due_date", "status")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _meeting(row: sqlite3.Row) -> dict[str, Any]:
    m = dict(row)
    m["attendees"] = json.loads(m.pop("attendees_json"))
    notes = m.pop("notes_json")
    m["notes"] = json.loads(notes) if notes else None
    m["warnings"] = json.loads(m.pop("warnings_json"))
    m["usage"] = json.loads(m.pop("usage_json"))
    m["has_audio"] = m.pop("audio_path") is not None
    return m


def _item(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["segments"] = json.loads(item.pop("segments_json"))
    item["flags"] = json.loads(item.pop("flags_json"))
    ai = item.pop("ai_json")
    item["ai_proposal"] = json.loads(ai) if ai else None
    item["quote_checked"] = bool(item["quote_checked"])
    item["edited"] = bool(item["edited"])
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
        """At startup: jobs that were running when the server stopped can't still be running."""
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE meetings SET status = 'failed', updated_at = ?, error = "
                f"'Interrupted: the server stopped before this finished. Press Retry.' "
                f"WHERE status IN ({','.join('?' * len(RUNNING))})",
                (now(), *RUNNING),
            )
        return cur.rowcount

    # ---------- meetings ----------

    def create_meeting(
        self,
        *,
        title: str,
        meeting_date: str | None,
        attendees: list[str],
        source_kind: str,
        source_name: str,
        language: str,
        notes_language: str,
    ) -> str:
        meeting_id = f"mtg_{uuid.uuid4().hex[:12]}"
        stamp = now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO meetings (id, title, meeting_date, attendees_json, source_kind, source_name, language, "
                "notes_language, status, consent_at, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?)",
                (meeting_id, title, meeting_date, json.dumps(attendees), source_kind, source_name, language,
                 notes_language, stamp, stamp, stamp),
            )
        return meeting_id

    def get_meeting(self, meeting_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
        return _meeting(row) if row else None

    def audio_path(self, meeting_id: str) -> Path | None:
        with self._connect() as conn:
            row = conn.execute("SELECT audio_path FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
        return Path(row["audio_path"]) if row and row["audio_path"] else None

    def list_meetings(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT m.id, m.title, m.meeting_date, m.source_kind, m.source_name, m.status, m.created_at, "
                "(SELECT COUNT(*) FROM action_items a WHERE a.meeting_id = m.id AND a.status = 'needs_review') "
                "AS items_to_review FROM meetings m ORDER BY m.created_at DESC, m.rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_audio_path(self, meeting_id: str, path: Path | None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE meetings SET audio_path = ?, updated_at = ? WHERE id = ?",
                (str(path) if path else None, now(), meeting_id),
            )

    def set_status(self, meeting_id: str, status: str, error: str | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE meetings SET status = ?, error = ?, updated_at = ? WHERE id = ?",
                (status, error, now(), meeting_id),
            )

    def requeue_failed(self, meeting_id: str) -> bool:
        """failed -> queued. False if the meeting isn't in the failed state."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE meetings SET status = 'queued', error = NULL, updated_at = ? WHERE id = ? AND status = 'failed'",
                (now(), meeting_id),
            )
        return cur.rowcount == 1

    def set_progress(self, meeting_id: str, progress: float) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE meetings SET progress = ? WHERE id = ?", (round(progress, 3), meeting_id))

    def add_usage(self, meeting_id: str, usage: dict[str, Any]) -> None:
        from .llm import Usage  # local import keeps db.py free of the SDK at import time

        with self._connect() as conn:
            row = conn.execute("SELECT usage_json FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
            total = Usage.from_dict(json.loads(row["usage_json"]) if row else {})
            total.merge(Usage.from_dict(usage))
            conn.execute("UPDATE meetings SET usage_json = ? WHERE id = ?", (json.dumps(total.to_dict()), meeting_id))

    # ---------- transcript ----------

    def save_transcript(
        self, meeting_id: str, segments: list[Segment], language: str | None = None, duration: float | None = None
    ) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM segments WHERE meeting_id = ?", (meeting_id,))
            conn.executemany(
                "INSERT INTO segments (meeting_id, position, id, start_s, end_s, speaker, text) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(meeting_id, i, s.id, s.start, s.end, s.speaker, s.text) for i, s in enumerate(segments)],
            )
            if language is not None:
                conn.execute("UPDATE meetings SET language = ? WHERE id = ?", (language, meeting_id))
            if duration is not None:
                conn.execute("UPDATE meetings SET duration_seconds = ? WHERE id = ?", (duration, meeting_id))
            conn.execute("UPDATE meetings SET progress = 1, updated_at = ? WHERE id = ?", (now(), meeting_id))

    def get_segments(self, meeting_id: str) -> list[Segment]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, start_s, end_s, speaker, text FROM segments WHERE meeting_id = ? ORDER BY position",
                (meeting_id,),
            ).fetchall()
        return [Segment(id=r["id"], start=r["start_s"], end=r["end_s"], speaker=r["speaker"], text=r["text"])
                for r in rows]

    # ---------- notes and action items ----------

    def save_notes(
        self, meeting_id: str, notes: dict[str, Any], items: list[dict[str, Any]], warnings: list[str]
    ) -> None:
        """Store checked notes and their action items, and open the meeting for review, in one transaction."""
        with self._connect() as conn:
            conn.execute("DELETE FROM action_items WHERE meeting_id = ?", (meeting_id,))
            conn.executemany(
                "INSERT INTO action_items (meeting_id, position, task, owner, due_date, due_text, segments_json, "
                "quote, quote_checked, flags_json, ai_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (meeting_id, i, it["task"], it["owner"], it["due_date"], it["due_text"], json.dumps(it["segments"]),
                     it["quote"], int(it["quote_checked"]), json.dumps(it["flags"]), json.dumps(it["ai_proposal"]))
                    for i, it in enumerate(items)
                ],
            )
            conn.execute(
                "UPDATE meetings SET notes_json = ?, warnings_json = ?, status = 'review', error = NULL, "
                "updated_at = ? WHERE id = ?",
                (json.dumps(notes), json.dumps(warnings), now(), meeting_id),
            )

    def list_items(self, meeting_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM action_items WHERE meeting_id = ? ORDER BY position, id", (meeting_id,)
            ).fetchall()
        return [_item(r) for r in rows]

    def get_item(self, meeting_id: str, item_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM action_items WHERE meeting_id = ? AND id = ?", (meeting_id, item_id)
            ).fetchone()
        return _item(row) if row else None

    def update_item(self, meeting_id: str, item_id: int, changes: dict[str, Any]) -> None:
        """Apply a reviewer's changes. Editing the text, owner or date marks the item as edited."""
        fields = {k: v for k, v in changes.items() if k in ITEM_FIELDS}
        if not fields:
            return
        sets = [f"{k} = ?" for k in fields]
        values: list[Any] = list(fields.values())
        if any(k != "status" for k in fields):
            sets.append("edited = 1")
        sets.append("reviewed_at = ?")
        values.append(now())
        with self._connect() as conn:
            conn.execute(
                f"UPDATE action_items SET {', '.join(sets)} WHERE meeting_id = ? AND id = ?",
                (*values, meeting_id, item_id),
            )

    def add_item(self, meeting_id: str, task: str, owner: str, due_date: str) -> int:
        """An item the AI missed, added by a reviewer. It counts as accepted."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM action_items WHERE meeting_id = ?", (meeting_id,)
            ).fetchone()
            cur = conn.execute(
                "INSERT INTO action_items (meeting_id, position, task, owner, due_date, flags_json, status, source, "
                "reviewed_at) VALUES (?, ?, ?, ?, ?, ?, 'accepted', 'reviewer', ?)",
                (meeting_id, row[0], task, owner, due_date, json.dumps(["added_by_reviewer"]), now()),
            )
        return int(cur.lastrowid)

    def delete_meeting(self, meeting_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))
        return cur.rowcount == 1
