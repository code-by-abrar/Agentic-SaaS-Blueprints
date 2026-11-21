"""SQLite storage: calls, their turns, held slots, bookings and callback requests.

Uses only the Python standard library. Each operation opens its own short-lived
connection. Anything that reserves a bay (holding or confirming a slot) runs inside
`BEGIN IMMEDIATE`, so two calls can't take the last bay at the same moment.
Times are stored as UTC ISO strings, which sort and compare correctly as text.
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

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id           TEXT PRIMARY KEY,
    channel      TEXT NOT NULL DEFAULT 'web' CHECK (channel IN ('web', 'phone')),
    language     TEXT NOT NULL DEFAULT 'auto',   -- what the caller picked for speech-to-text
    status       TEXT NOT NULL CHECK (status IN ('active', 'ended')),
    end_reason   TEXT NOT NULL DEFAULT '',       -- caller_hung_up, assistant_ended, turn_limit
    turns        INTEGER NOT NULL DEFAULT 0,     -- caller turns so far
    history_json TEXT NOT NULL DEFAULT '[]',     -- the exact Messages API history, thinking blocks included
    usage_json   TEXT NOT NULL DEFAULT '{}',
    pending_note TEXT NOT NULL DEFAULT '',       -- told to the model next turn, e.g. what the caller heard instead
    started_at   TEXT NOT NULL,
    ended_at     TEXT
);

CREATE TABLE IF NOT EXISTS turns (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id      TEXT NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
    turn_no      INTEGER NOT NULL,               -- 0 is the greeting
    caller_text  TEXT NOT NULL DEFAULT '',
    source       TEXT NOT NULL CHECK (source IN ('greeting', 'voice', 'text')),
    reply_text   TEXT NOT NULL,
    reply_lang   TEXT NOT NULL DEFAULT 'en',
    stt_ms       INTEGER,
    llm_ms       INTEGER,
    tools_json   TEXT NOT NULL DEFAULT '[]',     -- [{name, ok, code, changed}] for every tool call in the turn
    flags_json   TEXT NOT NULL DEFAULT '[]',     -- reply checks and failures: unknown_price, too_long, api_error, ...
    usage_json   TEXT NOT NULL DEFAULT '{}',
    created_at   TEXT NOT NULL,
    UNIQUE (call_id, turn_no)
);

-- A slot reserved while the caller hears the details read back. It counts
-- against bay capacity until it is confirmed, released or expires.
CREATE TABLE IF NOT EXISTS holds (
    id            TEXT PRIMARY KEY,
    call_id       TEXT NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
    service_id    TEXT NOT NULL,
    start_at      TEXT NOT NULL,
    end_at        TEXT NOT NULL,
    customer_name TEXT NOT NULL,
    phone         TEXT NOT NULL,                 -- E.164, e.g. +923001234567
    car           TEXT NOT NULL,
    turn_no       INTEGER NOT NULL,              -- the caller turn in which it was read back
    expires_at    TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('active', 'confirmed', 'released'))
);
CREATE INDEX IF NOT EXISTS idx_holds_time ON holds(status, start_at);

CREATE TABLE IF NOT EXISTS bookings (
    code          TEXT PRIMARY KEY,              -- read out to the caller, e.g. K7MP
    call_id       TEXT REFERENCES calls(id) ON DELETE SET NULL,
    service_id    TEXT NOT NULL,
    start_at      TEXT NOT NULL,
    end_at        TEXT NOT NULL,
    customer_name TEXT NOT NULL,
    phone         TEXT NOT NULL,
    car           TEXT NOT NULL,
    price         INTEGER NOT NULL,              -- the list price when it was booked
    status        TEXT NOT NULL CHECK (status IN ('booked', 'cancelled')),
    created_at    TEXT NOT NULL,
    cancelled_at  TEXT,
    cancel_call_id TEXT
);
CREATE INDEX IF NOT EXISTS idx_bookings_time ON bookings(status, start_at);

-- find_booking was called for this code in this call, at this turn. Cancelling
-- needs a later caller turn, so the caller heard the booking read back first.
CREATE TABLE IF NOT EXISTS lookups (
    call_id  TEXT NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
    code     TEXT NOT NULL,
    turn_no  INTEGER NOT NULL,
    PRIMARY KEY (call_id, code)
);

CREATE TABLE IF NOT EXISTS callbacks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id     TEXT REFERENCES calls(id) ON DELETE SET NULL,
    name        TEXT NOT NULL DEFAULT '',
    phone       TEXT NOT NULL DEFAULT '',
    reason      TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    created_at  TEXT NOT NULL,
    done_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_calls_started ON calls(started_at);
"""


def utc_iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def from_iso(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _json_fields(row: sqlite3.Row, *names: str) -> dict[str, Any]:
    data = dict(row)
    for name in names:
        data[name.removesuffix("_json")] = json.loads(data.pop(name))
    return data


class Database:
    def __init__(self, path: Path):
        self.path = path

    def init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            yield con
        finally:
            con.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """A write transaction that takes the lock up front, so a capacity check and the
        insert that follows it can't interleave with another call doing the same."""
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")

    # ---- calls -------------------------------------------------------------

    def create_call(self, language: str, now: datetime) -> str:
        call_id = uuid.uuid4().hex[:12]
        with self.connect() as con:
            con.execute(
                "INSERT INTO calls (id, language, status, started_at) VALUES (?, ?, 'active', ?)",
                (call_id, language, utc_iso(now)),
            )
        return call_id

    def get_call(self, call_id: str) -> dict[str, Any] | None:
        with self.connect() as con:
            row = con.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
        return _json_fields(row, "history_json", "usage_json") if row else None

    def save_call_state(self, call_id: str, *, turns: int, history: list[dict[str, Any]],
                        usage: dict[str, Any], pending_note: str) -> None:
        with self.connect() as con:
            con.execute(
                "UPDATE calls SET turns = ?, history_json = ?, usage_json = ?, pending_note = ? WHERE id = ?",
                (turns, json.dumps(history, ensure_ascii=False), json.dumps(usage), pending_note, call_id),
            )

    def end_call(self, call_id: str, reason: str, now: datetime) -> None:
        """Ends the call and releases any slot it still holds."""
        with self.transaction() as con:
            con.execute(
                "UPDATE calls SET status = 'ended', end_reason = ?, ended_at = ? WHERE id = ? AND status = 'active'",
                (reason, utc_iso(now), call_id),
            )
            con.execute("UPDATE holds SET status = 'released' WHERE call_id = ? AND status = 'active'", (call_id,))

    def list_calls(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute(
                """SELECT c.id, c.status, c.end_reason, c.turns, c.started_at, c.ended_at, c.usage_json,
                          (SELECT COUNT(*) FROM bookings b WHERE b.call_id = c.id) AS bookings,
                          (SELECT COUNT(*) FROM callbacks k WHERE k.call_id = c.id) AS callbacks
                   FROM calls c ORDER BY c.started_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [_json_fields(r, "usage_json") for r in rows]

    # ---- turns -------------------------------------------------------------

    def add_turn(self, call_id: str, turn: dict[str, Any], now: datetime) -> None:
        with self.connect() as con:
            con.execute(
                """INSERT INTO turns (call_id, turn_no, caller_text, source, reply_text, reply_lang, stt_ms, llm_ms,
                                      tools_json, flags_json, usage_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (call_id, turn["turn_no"], turn.get("caller_text", ""), turn["source"], turn["reply_text"],
                 turn.get("reply_lang", "en"), turn.get("stt_ms"), turn.get("llm_ms"),
                 json.dumps(turn.get("tools", [])), json.dumps(turn.get("flags", [])),
                 json.dumps(turn.get("usage", {})), utc_iso(now)),
            )

    def list_turns(self, call_id: str) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute("SELECT * FROM turns WHERE call_id = ? ORDER BY turn_no", (call_id,)).fetchall()
        return [_json_fields(r, "tools_json", "flags_json", "usage_json") for r in rows]

    # ---- capacity ----------------------------------------------------------

    @staticmethod
    def busy_intervals(con: sqlite3.Connection, start: datetime, end: datetime, now: datetime,
                       exclude_call: str | None = None) -> list[tuple[datetime, datetime]]:
        """Bookings and unexpired holds that overlap [start, end), leaving out holds of `exclude_call`."""
        lo, hi, current = utc_iso(start), utc_iso(end), utc_iso(now)
        rows = con.execute(
            """SELECT start_at, end_at FROM bookings WHERE status = 'booked' AND start_at < ? AND end_at > ?
               UNION ALL
               SELECT start_at, end_at FROM holds
               WHERE status = 'active' AND expires_at > ? AND start_at < ? AND end_at > ? AND call_id != ?""",
            (hi, lo, current, hi, lo, exclude_call or ""),
        ).fetchall()
        return [(from_iso(r["start_at"]), from_iso(r["end_at"])) for r in rows]

    def busy_between(self, start: datetime, end: datetime, now: datetime) -> list[tuple[datetime, datetime]]:
        with self.connect() as con:
            return self.busy_intervals(con, start, end, now)

    # ---- holds and bookings -------------------------------------------------

    @staticmethod
    def active_hold(con: sqlite3.Connection, call_id: str, now: datetime) -> dict[str, Any] | None:
        row = con.execute(
            "SELECT * FROM holds WHERE call_id = ? AND status = 'active' AND expires_at > ? ORDER BY rowid DESC",
            (call_id, utc_iso(now)),
        ).fetchone()
        return dict(row) if row else None

    def current_hold(self, call_id: str, now: datetime) -> dict[str, Any] | None:
        with self.connect() as con:
            return self.active_hold(con, call_id, now)

    def get_hold(self, hold_id: str) -> dict[str, Any] | None:
        with self.connect() as con:
            row = con.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()
        return dict(row) if row else None

    def get_booking(self, code: str) -> dict[str, Any] | None:
        with self.connect() as con:
            row = con.execute("SELECT * FROM bookings WHERE code = ?", (code,)).fetchone()
        return dict(row) if row else None

    def bookings_between(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute(
                "SELECT * FROM bookings WHERE start_at >= ? AND start_at < ? ORDER BY start_at, code",
                (utc_iso(start), utc_iso(end)),
            ).fetchall()
        return [dict(r) for r in rows]

    def call_bookings(self, call_id: str) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute(
                "SELECT * FROM bookings WHERE call_id = ? OR cancel_call_id = ? ORDER BY created_at",
                (call_id, call_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def record_lookup(self, call_id: str, code: str, turn_no: int) -> None:
        with self.connect() as con:
            con.execute(
                """INSERT INTO lookups (call_id, code, turn_no) VALUES (?, ?, ?)
                   ON CONFLICT (call_id, code) DO UPDATE SET turn_no = excluded.turn_no""",
                (call_id, code, turn_no),
            )

    def lookup_turn(self, call_id: str, code: str) -> int | None:
        with self.connect() as con:
            row = con.execute("SELECT turn_no FROM lookups WHERE call_id = ? AND code = ?", (call_id, code)).fetchone()
        return row["turn_no"] if row else None

    # ---- callbacks ---------------------------------------------------------

    def add_callback(self, call_id: str | None, name: str, phone: str, reason: str, now: datetime) -> int:
        with self.connect() as con:
            cur = con.execute(
                "INSERT INTO callbacks (call_id, name, phone, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                (call_id, name, phone, reason, utc_iso(now)),
            )
            return int(cur.lastrowid)

    def list_callbacks(self, status: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as con:
            if status:
                rows = con.execute(
                    "SELECT * FROM callbacks WHERE status = ? ORDER BY created_at DESC", (status,)
                ).fetchall()
            else:
                rows = con.execute("SELECT * FROM callbacks ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def call_callbacks(self, call_id: str) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute("SELECT * FROM callbacks WHERE call_id = ? ORDER BY id", (call_id,)).fetchall()
        return [dict(r) for r in rows]

    def mark_callback_done(self, callback_id: int, now: datetime) -> bool:
        with self.connect() as con:
            cur = con.execute(
                "UPDATE callbacks SET status = 'done', done_at = ? WHERE id = ? AND status = 'open'",
                (utc_iso(now), callback_id),
            )
            return cur.rowcount == 1
