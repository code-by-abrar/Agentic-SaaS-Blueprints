"""SQLite storage: photos, cases (diagnoses and expert requests), conversations and messages.

Uses only the Python standard library. Each call opens its own short-lived
connection, which is simple and safe with FastAPI's thread pool.
The production design uses PostgreSQL plus object storage for photos
(see ../04-data-model.md).

Photos and history:
- A photo is stored once (already shrunk and stripped of metadata by photos.py).
- Stored messages refer to it as {"type": "image", "photo_id": "P-..."}.
  `load_messages()` swaps that for the real base64 image block, so every
  request replays exactly the same bytes and the history stays small.
"""

from __future__ import annotations

import base64
import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .photos import ProcessedPhoto

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id         TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photos (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    sha256          TEXT NOT NULL,
    media_type      TEXT NOT NULL,
    width           INTEGER NOT NULL,
    height          INTEGER NOT NULL,
    data            BLOB NOT NULL,          -- re-encoded JPEG, no EXIF/GPS
    created_at      TEXT NOT NULL,
    UNIQUE (conversation_id, sha256)        -- the same photo sent twice is stored once
);

CREATE TABLE IF NOT EXISTS cases (
    id                TEXT PRIMARY KEY,
    conversation_id   TEXT NOT NULL REFERENCES conversations(id),
    kind              TEXT NOT NULL CHECK (kind IN ('diagnosis', 'expert_request')),
    crop              TEXT NOT NULL,
    problem_id        TEXT NOT NULL,         -- guide id, 'unknown' or 'no-problem-seen'
    confidence        TEXT NOT NULL CHECK (confidence IN ('low', 'medium', 'high')),
    observed_signs    TEXT NOT NULL DEFAULT '',  -- what the model says it saw, for the expert and for evals
    farmer_text       TEXT NOT NULL DEFAULT '',  -- the farmer's message, for the expert
    status            TEXT NOT NULL CHECK (status IN ('advised', 'expert_review', 'reviewed')),
    card_json         TEXT NOT NULL,         -- exactly what the farmer was shown
    expert_note       TEXT,
    reviewed_at       TEXT,
    note_delivered_at TEXT,                  -- when the expert's note was passed to the agent
    created_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cases_status ON cases(status, created_at);
CREATE INDEX IF NOT EXISTS idx_cases_conversation ON cases(conversation_id, created_at);

-- Messages are stored in Messages API format (with photo references) and only
-- ever appended. Thinking blocks must be sent back unchanged. 'system' rows carry
-- expert answers (written by the server, never by the farmer).
CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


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

    # ---------- conversations ----------

    def create_conversation(self) -> str:
        conversation_id = f"conv_{uuid.uuid4().hex[:16]}"
        now = iso(utcnow())
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO conversations (id, created_at, updated_at) VALUES (?, ?, ?)",
                (conversation_id, now, now),
            )
        return conversation_id

    def conversation_exists(self, conversation_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        return row is not None

    # ---------- photos ----------

    def add_photo(self, conversation_id: str, photo: ProcessedPhoto) -> str:
        """Store a photo; the same bytes in the same conversation return the existing id."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM photos WHERE conversation_id = ? AND sha256 = ?", (conversation_id, photo.sha256)
            ).fetchone()
            if row:
                return row["id"]
            photo_id = _new_id("P")
            conn.execute(
                "INSERT INTO photos (id, conversation_id, sha256, media_type, width, height, data, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    photo_id,
                    conversation_id,
                    photo.sha256,
                    photo.media_type,
                    photo.width,
                    photo.height,
                    photo.data,
                    iso(utcnow()),
                ),
            )
        return photo_id

    def has_photo(self, conversation_id: str, sha256: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM photos WHERE conversation_id = ? AND sha256 = ?", (conversation_id, sha256)
            ).fetchone()
        return row is not None

    def count_photos(self, conversation_id: str) -> int:
        with self._connect() as conn:
            return int(
                conn.execute("SELECT COUNT(*) FROM photos WHERE conversation_id = ?", (conversation_id,)).fetchone()[0]
            )

    def get_photo(self, photo_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM photos WHERE id = ?", (photo_id,)).fetchone()
        return dict(row) if row else None

    def photo_ids(self, conversation_id: str) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM photos WHERE conversation_id = ? ORDER BY created_at, rowid", (conversation_id,)
            ).fetchall()
        return [r["id"] for r in rows]

    # ---------- cases ----------

    def create_case(
        self,
        *,
        conversation_id: str,
        kind: str,
        crop: str,
        problem_id: str,
        confidence: str,
        status: str,
        card: dict[str, Any],
        observed_signs: str = "",
        farmer_text: str = "",
    ) -> str:
        case_id = _new_id("K")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO cases (id, conversation_id, kind, crop, problem_id, confidence, observed_signs, "
                "farmer_text, status, card_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    case_id,
                    conversation_id,
                    kind,
                    crop,
                    problem_id,
                    confidence,
                    observed_signs,
                    farmer_text,
                    status,
                    json.dumps({**card, "case_id": case_id}),
                    iso(utcnow()),
                ),
            )
        return case_id

    def get_case(self, case_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
        return _case(row) if row else None

    def cases_for(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM cases WHERE conversation_id = ? ORDER BY created_at, rowid", (conversation_id,)
            ).fetchall()
        return [_case(r) for r in rows]

    def list_cases(self, status: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM cases"
        params: tuple[Any, ...] = ()
        if status:
            sql += " WHERE status = ?"
            params = (status,)
        with self._connect() as conn:
            rows = conn.execute(sql + " ORDER BY created_at, rowid", params).fetchall()
        return [_case(r) for r in rows]

    def open_expert_request(self, conversation_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM cases WHERE conversation_id = ? AND kind = 'expert_request' AND status = 'expert_review'",
                (conversation_id,),
            ).fetchone()
        return _case(row) if row else None

    def review_case(self, case_id: str, note: str) -> bool:
        """expert_review -> reviewed. Returns False if the case was not waiting for review."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE cases SET status = 'reviewed', expert_note = ?, reviewed_at = ? "
                "WHERE id = ? AND status = 'expert_review'",
                (note, iso(utcnow()), case_id),
            )
        return cur.rowcount == 1

    def undelivered_notes(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM cases WHERE conversation_id = ? AND status = 'reviewed' AND note_delivered_at IS NULL "
                "ORDER BY reviewed_at, rowid",
                (conversation_id,),
            ).fetchall()
        return [_case(r) for r in rows]

    # ---------- messages ----------

    def load_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        """Stored form: images appear as {"type": "image", "photo_id": ...}. See hydrate()."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT role, content_json FROM messages WHERE conversation_id = ? ORDER BY id",
                (conversation_id,),
            ).fetchall()
        return [{"role": r["role"], "content": json.loads(r["content_json"])} for r in rows]

    def append_turn(
        self, conversation_id: str, messages: list[dict[str, Any]], delivered_case_ids: list[str] | None = None
    ) -> None:
        """Append one finished agent turn, and mark expert notes it carried, in one transaction."""
        now = iso(utcnow())
        with self._connect() as conn:
            conn.executemany(
                "INSERT INTO messages (conversation_id, role, content_json, created_at) VALUES (?, ?, ?, ?)",
                [(conversation_id, m["role"], json.dumps(m["content"]), now) for m in messages],
            )
            for case_id in delivered_case_ids or []:
                conn.execute("UPDATE cases SET note_delivered_at = ? WHERE id = ?", (now, case_id))
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))

    def hydrate(self, messages: list[dict[str, Any]], cache: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        """Return a copy of `messages` with photo references replaced by real image blocks."""
        cache = {} if cache is None else cache
        out = []
        for message in messages:
            content = message["content"]
            if isinstance(content, list) and any(_is_photo_ref(b) for b in content):
                content = [self._image_block(b["photo_id"], cache) if _is_photo_ref(b) else b for b in content]
            out.append({"role": message["role"], "content": content})
        return out

    def _image_block(self, photo_id: str, cache: dict[str, dict[str, Any]]) -> dict[str, Any]:
        if photo_id not in cache:
            photo = self.get_photo(photo_id)
            if photo is None:
                raise LookupError(f"photo {photo_id} is missing from storage")
            cache[photo_id] = image_block(photo["media_type"], photo["data"])
        return cache[photo_id]


def image_block(media_type: str, data: bytes) -> dict[str, Any]:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": media_type, "data": base64.standard_b64encode(data).decode("ascii")},
    }


def photo_ref(photo_id: str) -> dict[str, Any]:
    return {"type": "image", "photo_id": photo_id}


def _is_photo_ref(block: Any) -> bool:
    return isinstance(block, dict) and block.get("type") == "image" and "photo_id" in block


def _case(row: sqlite3.Row) -> dict[str, Any]:
    case = dict(row)
    case["card"] = json.loads(case.pop("card_json"))
    return case


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"
