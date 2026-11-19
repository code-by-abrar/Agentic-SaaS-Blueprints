"""SQLite storage: orders (seeded sample data), conversations, messages, tickets, refunds.

Uses only the Python standard library. Each call opens its own short-lived
connection, which is simple and safe with FastAPI's thread pool.
The production design uses PostgreSQL (see ../04-data-model.md).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id              TEXT PRIMARY KEY,
    email           TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('processing', 'shipped', 'delivered', 'cancelled')),
    items_json      TEXT NOT NULL,
    total           REAL NOT NULL,
    currency        TEXT NOT NULL,
    ordered_at      TEXT NOT NULL,
    delivered_at    TEXT,
    carrier         TEXT,
    tracking_number TEXT
);

CREATE TABLE IF NOT EXISTS conversations (
    id         TEXT PRIMARY KEY,
    status     TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'escalated')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Messages are stored exactly in Messages API format and only ever appended.
-- Thinking blocks must be sent back unchanged, so we never edit old rows.
CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);

CREATE TABLE IF NOT EXISTS tickets (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT REFERENCES conversations(id),
    category        TEXT NOT NULL,
    priority        TEXT NOT NULL,
    summary         TEXT NOT NULL,
    customer_email  TEXT NOT NULL,
    reason          TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS refunds (
    id         TEXT PRIMARY KEY,
    order_id   TEXT NOT NULL REFERENCES orders(id),
    amount     REAL NOT NULL,
    status     TEXT NOT NULL CHECK (status IN ('approved', 'pending_review')),
    ticket_id  TEXT REFERENCES tickets(id),
    created_at TEXT NOT NULL
);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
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

    # ---------- setup ----------

    def init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def seed_orders(self, seed_path: Path, now: datetime | None = None) -> int:
        """Insert sample orders if the table is empty.

        Dates in the seed file are relative ("delivered 5 days ago"), so the
        refund window rules behave the same whenever you run the demo.
        """
        now = now or utcnow()
        with self._connect() as conn:
            if conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]:
                return 0
            rows = json.loads(seed_path.read_text(encoding="utf-8"))
            for row in rows:
                delivered = row.get("delivered_days_ago")
                conn.execute(
                    "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        row["id"],
                        row["email"].lower(),
                        row["status"],
                        json.dumps(row["items"]),
                        row["total"],
                        row["currency"],
                        _iso(now - timedelta(days=row["ordered_days_ago"])),
                        _iso(now - timedelta(days=delivered)) if delivered is not None else None,
                        row.get("carrier"),
                        row.get("tracking_number"),
                    ),
                )
            return len(rows)

    # ---------- orders ----------

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id.strip().upper(),)).fetchone()
        if row is None:
            return None
        order = dict(row)
        order["items"] = json.loads(order.pop("items_json"))
        return order

    # ---------- conversations & messages ----------

    def create_conversation(self) -> str:
        conversation_id = f"conv_{uuid.uuid4().hex[:16]}"
        now = _iso(utcnow())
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

    def load_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT role, content_json FROM messages WHERE conversation_id = ? ORDER BY id",
                (conversation_id,),
            ).fetchall()
        return [{"role": r["role"], "content": json.loads(r["content_json"])} for r in rows]

    def append_messages(self, conversation_id: str, messages: list[dict[str, Any]], escalated: bool) -> None:
        """Append one finished agent turn in a single transaction."""
        now = _iso(utcnow())
        with self._connect() as conn:
            conn.executemany(
                "INSERT INTO messages (conversation_id, role, content_json, created_at) VALUES (?, ?, ?, ?)",
                [(conversation_id, m["role"], json.dumps(m["content"]), now) for m in messages],
            )
            conn.execute(
                "UPDATE conversations SET updated_at = ?, status = CASE WHEN ? THEN 'escalated' ELSE status END "
                "WHERE id = ?",
                (now, escalated, conversation_id),
            )

    # ---------- tickets ----------

    def create_ticket(
        self,
        *,
        conversation_id: str | None,
        category: str,
        priority: str,
        summary: str,
        customer_email: str,
        reason: str,
    ) -> str:
        ticket_id = f"T-{uuid.uuid4().hex[:6].upper()}"
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO tickets (id, conversation_id, category, priority, summary, customer_email, reason, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (ticket_id, conversation_id, category, priority, summary, customer_email, reason, _iso(utcnow())),
            )
        return ticket_id

    def list_tickets(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM tickets ORDER BY created_at DESC, id").fetchall()
        return [dict(r) for r in rows]

    # ---------- refunds ----------

    def refunds_for_order(self, order_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM refunds WHERE order_id = ?", (order_id,)).fetchall()
        return [dict(r) for r in rows]

    def create_refund(self, *, order_id: str, amount: float, status: str, ticket_id: str | None) -> str:
        refund_id = f"R-{uuid.uuid4().hex[:6].upper()}"
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO refunds (id, order_id, amount, status, ticket_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (refund_id, order_id, amount, status, ticket_id, _iso(utcnow())),
            )
        return refund_id
