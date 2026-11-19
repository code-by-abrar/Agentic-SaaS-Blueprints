"""SQLite storage: customers, ledger entries, reminders, conversations and messages.

Uses only the Python standard library. Each call opens its own short-lived
connection, which is simple and safe with FastAPI's thread pool.
The production design uses PostgreSQL (see ../04-data-model.md).

Ledger rules (enforced here and in tools.py):
- Amounts are whole rupees (INTEGER), never floats.
- An entry's kind, amount and customer never change after it is written.
  Mistakes are fixed with a new 'reversal' entry, so the history stays honest.
- The only field that changes is `status`: pending -> confirmed or rejected.
- A customer's balance is SUM(delta) over confirmed entries. Positive = they owe the shop.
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
CREATE TABLE IF NOT EXISTS customers (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    label      TEXT NOT NULL DEFAULT '',      -- tells two people with the same name apart, e.g. 'doodh wala'
    phone      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entries (
    id                TEXT PRIMARY KEY,
    customer_id       TEXT NOT NULL REFERENCES customers(id),
    kind              TEXT NOT NULL CHECK (kind IN ('credit', 'payment', 'reversal')),
    amount            INTEGER NOT NULL CHECK (amount > 0),
    delta             INTEGER NOT NULL,       -- effect on the balance: credit +amount, payment -amount
    note              TEXT NOT NULL DEFAULT '',
    status            TEXT NOT NULL CHECK (status IN ('confirmed', 'pending', 'rejected')),
    reverses_entry_id TEXT REFERENCES entries(id),
    source_text       TEXT NOT NULL DEFAULT '',  -- the shopkeeper's original message, for audit
    conversation_id   TEXT,
    created_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entries_customer ON entries(customer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_entries_reverses ON entries(reverses_entry_id);

CREATE TABLE IF NOT EXISTS reminders (
    id          TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(id),
    balance     INTEGER NOT NULL,
    text        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id         TEXT PRIMARY KEY,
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
"""

DELTA_SIGN = {"credit": 1, "payment": -1}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value)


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

    def seed(self, seed_path: Path, now: datetime | None = None) -> int:
        """Insert sample customers and entries if the shop is empty.

        Dates in the seed file are relative ("12 days ago"), so balances and
        reminder rules look the same whenever you run the demo.
        """
        now = now or utcnow()
        with self._connect() as conn:
            if conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]:
                return 0
            rows = json.loads(seed_path.read_text(encoding="utf-8"))
            for row in rows:
                created = now - timedelta(days=max(e["days_ago"] for e in row["entries"]) + 1) if row["entries"] else now
                conn.execute(
                    "INSERT INTO customers (id, name, label, phone, created_at) VALUES (?, ?, ?, ?, ?)",
                    (row["id"], row["name"], row.get("label", ""), row.get("phone", ""), iso(created)),
                )
                for entry in row["entries"]:
                    conn.execute(
                        "INSERT INTO entries (id, customer_id, kind, amount, delta, note, status, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, 'confirmed', ?)",
                        (
                            _new_id("E"),
                            row["id"],
                            entry["kind"],
                            entry["amount"],
                            DELTA_SIGN[entry["kind"]] * entry["amount"],
                            entry.get("note", ""),
                            iso(now - timedelta(days=entry["days_ago"])),
                        ),
                    )
            return len(rows)

    # ---------- customers ----------

    def list_customers(self) -> list[dict[str, Any]]:
        """All customers with their confirmed balance and pending count, biggest balance first."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT c.*,
                       COALESCE(SUM(CASE WHEN e.status = 'confirmed' THEN e.delta END), 0) AS balance,
                       COUNT(CASE WHEN e.status = 'pending' THEN 1 END)                    AS pending_count,
                       MAX(CASE WHEN e.status = 'confirmed' AND e.kind = 'payment' THEN e.created_at END)
                           AS last_payment_at
                FROM customers c LEFT JOIN entries e ON e.customer_id = c.id
                GROUP BY c.id
                ORDER BY balance DESC, c.name
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def get_customer(self, customer_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
        return dict(row) if row else None

    def create_customer(self, name: str, label: str, phone: str) -> str:
        with self._connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
            customer_id = f"C-{count + 1:03d}"
            while conn.execute("SELECT 1 FROM customers WHERE id = ?", (customer_id,)).fetchone():
                count += 1
                customer_id = f"C-{count + 1:03d}"
            conn.execute(
                "INSERT INTO customers (id, name, label, phone, created_at) VALUES (?, ?, ?, ?, ?)",
                (customer_id, name, label, phone, iso(utcnow())),
            )
        return customer_id

    def balance(self, customer_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(delta), 0) FROM entries WHERE customer_id = ? AND status = 'confirmed'",
                (customer_id,),
            ).fetchone()
        return int(row[0])

    # ---------- entries ----------

    def get_entry(self, entry_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
        return dict(row) if row else None

    def entries_for(self, customer_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        """Newest first."""
        sql = "SELECT * FROM entries WHERE customer_id = ? ORDER BY created_at DESC, rowid DESC"
        params: tuple[Any, ...] = (customer_id,)
        if limit is not None:
            sql += " LIMIT ?"
            params += (limit,)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def is_reversed(self, entry_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM entries WHERE reverses_entry_id = ? AND status != 'rejected'", (entry_id,)
            ).fetchone()
        return row is not None

    def create_entry(
        self,
        *,
        customer_id: str,
        kind: str,
        amount: int,
        delta: int,
        note: str,
        status: str,
        source_text: str = "",
        conversation_id: str | None = None,
        reverses_entry_id: str | None = None,
    ) -> str:
        entry_id = _new_id("E")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO entries (id, customer_id, kind, amount, delta, note, status, reverses_entry_id, "
                "source_text, conversation_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    entry_id,
                    customer_id,
                    kind,
                    amount,
                    delta,
                    note,
                    status,
                    reverses_entry_id,
                    source_text,
                    conversation_id,
                    iso(utcnow()),
                ),
            )
        return entry_id

    def set_pending_status(self, entry_id: str, status: str) -> bool:
        """pending -> confirmed or rejected. Returns False if the entry was not pending."""
        if status not in ("confirmed", "rejected"):
            raise ValueError("status must be 'confirmed' or 'rejected'")
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE entries SET status = ? WHERE id = ? AND status = 'pending'", (status, entry_id)
            )
        return cur.rowcount == 1

    def list_pending(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT e.*, c.name AS customer_name, c.label AS customer_label FROM entries e "
                "JOIN customers c ON c.id = e.customer_id WHERE e.status = 'pending' ORDER BY e.created_at"
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------- reminders ----------

    def last_reminder(self, customer_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM reminders WHERE customer_id = ? ORDER BY created_at DESC LIMIT 1", (customer_id,)
            ).fetchone()
        return dict(row) if row else None

    def create_reminder(self, customer_id: str, balance: int, text: str) -> str:
        reminder_id = _new_id("R")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO reminders (id, customer_id, balance, text, created_at) VALUES (?, ?, ?, ?, ?)",
                (reminder_id, customer_id, balance, text, iso(utcnow())),
            )
        return reminder_id

    # ---------- conversations & messages ----------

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

    def load_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT role, content_json FROM messages WHERE conversation_id = ? ORDER BY id",
                (conversation_id,),
            ).fetchall()
        return [{"role": r["role"], "content": json.loads(r["content_json"])} for r in rows]

    def append_messages(self, conversation_id: str, messages: list[dict[str, Any]]) -> None:
        """Append one finished agent turn in a single transaction."""
        now = iso(utcnow())
        with self._connect() as conn:
            conn.executemany(
                "INSERT INTO messages (conversation_id, role, content_json, created_at) VALUES (?, ?, ?, ?)",
                [(conversation_id, m["role"], json.dumps(m["content"]), now) for m in messages],
            )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:6].upper()}"
