"""SQLite storage: one row per documentation project.

Uses only the Python standard library. Each call opens its own short-lived
connection, which is simple and safe with the background job threads.

The repository itself (the text Claude may read, plus the facts code found) is kept
as one zlib-compressed JSON blob: it is always read and written whole, and source
code compresses about 4 to 1. The production design keeps it in object storage
instead (see ../04-data-model.md).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id               TEXT PRIMARY KEY,
    source           TEXT NOT NULL CHECK (source IN ('upload', 'sample', 'github')),
    source_label     TEXT NOT NULL,        -- the zip's file name, the sample's name or the GitHub link
    github_json      TEXT,                 -- {"owner", "repo", "ref"} for a GitHub repository
    audience         TEXT NOT NULL CHECK (audience IN ('users', 'contributors')),
    dev_notes        TEXT NOT NULL DEFAULT '',  -- what the developer told the writer
    status           TEXT NOT NULL CHECK (status IN ('queued', 'fetching', 'writing', 'ready', 'failed')),
    project_name     TEXT NOT NULL DEFAULT '',  -- from the docs, for the project list
    snapshot         BLOB,                 -- zlib(JSON): the files Claude may read, what was skipped, the facts
    stats_json       TEXT NOT NULL DEFAULT '{}',  -- counts, skipped files, redactions, what fit in the prompt
    docs_json        TEXT,                 -- Claude's docs after code kept only what the repository backs
    run_notes_json   TEXT NOT NULL DEFAULT '[]',  -- what code left out of Claude's answer, and why
    readme_ai        TEXT,                 -- the README as generated, never changed, for evals
    readme_text      TEXT,                 -- the developer's version
    readme_edited    INTEGER NOT NULL DEFAULT 0 CHECK (readme_edited IN (0, 1)),
    flags_json       TEXT NOT NULL DEFAULT '[]',  -- checks on the README, run again on every edit
    page_flags_json  TEXT NOT NULL DEFAULT '[]',  -- checks on the API reference pages
    usage_json       TEXT NOT NULL DEFAULT '{}',
    error            TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_projects_created ON projects(created_at);
"""

RUNNING = ("queued", "fetching", "writing")
# Columns sent to the browser: everything except the (large) snapshot.
_DETAIL_COLUMNS = (
    "id, source, source_label, github_json, audience, dev_notes, status, project_name, stats_json, docs_json, "
    "run_notes_json, "
    "readme_ai, readme_text, readme_edited, flags_json, page_flags_json, usage_json, error, created_at, updated_at, "
    "snapshot IS NOT NULL AS has_snapshot"
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def pack(data: dict[str, Any]) -> bytes:
    return zlib.compress(json.dumps(data, separators=(",", ":")).encode("utf-8"), 6)


def unpack(blob: bytes) -> dict[str, Any]:
    return json.loads(zlib.decompress(blob).decode("utf-8"))


def _project(row: sqlite3.Row) -> dict[str, Any]:
    project = dict(row)
    for key in ("github_json", "docs_json"):
        raw = project.pop(key)
        project[key.removesuffix("_json")] = json.loads(raw) if raw else None
    for key in ("stats_json", "run_notes_json", "flags_json", "page_flags_json", "usage_json"):
        project[key.removesuffix("_json")] = json.loads(project.pop(key))
    project["readme_edited"] = bool(project["readme_edited"])
    project["has_snapshot"] = bool(project["has_snapshot"])
    return project


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open a connection, commit on success (rollback on error), always close."""
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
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
        """At startup: work that was running when the server stopped can't still be running."""
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE projects SET status = 'failed', updated_at = ?, error = "
                f"'Interrupted: the server stopped before this finished. Press Retry.' "
                f"WHERE status IN ({','.join('?' * len(RUNNING))})",
                (now(), *RUNNING),
            )
        return cur.rowcount

    def create_project(
        self,
        *,
        source: str,
        source_label: str,
        audience: str,
        dev_notes: str,
        status: str,
        github: dict[str, str] | None = None,
    ) -> str:
        project_id = f"doc_{uuid.uuid4().hex[:12]}"
        stamp = now()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO projects (id, source, source_label, github_json, audience, dev_notes, status, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, source, source_label, json.dumps(github) if github else None, audience, dev_notes,
                 status, stamp, stamp),
            )
        return project_id

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(f"SELECT {_DETAIL_COLUMNS} FROM projects WHERE id = ?", (project_id,)).fetchone()
        return _project(row) if row else None

    def list_projects(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, source, source_label, project_name, status, readme_edited, created_at FROM projects "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) | {"readme_edited": bool(r["readme_edited"])} for r in rows]

    def get_snapshot(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT snapshot FROM projects WHERE id = ?", (project_id,)).fetchone()
        return unpack(row["snapshot"]) if row and row["snapshot"] is not None else None

    def save_snapshot(self, project_id: str, data: dict[str, Any], stats: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET snapshot = ?, stats_json = ?, updated_at = ? WHERE id = ?",
                (pack(data), json.dumps(stats), now(), project_id),
            )

    def update_stats(self, project_id: str, stats: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE projects SET stats_json = ? WHERE id = ?", (json.dumps(stats), project_id))

    def set_status(self, project_id: str, status: str, error: str | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET status = ?, error = ?, updated_at = ? WHERE id = ?",
                (status, error, now(), project_id),
            )

    def requeue(self, project_id: str, *, from_status: str, to_status: str, audience: str | None = None,
                dev_notes: str | None = None) -> bool:
        """Move a project back into the queue (retry, regenerate). False if it wasn't in `from_status`."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE projects SET status = ?, error = NULL, audience = COALESCE(?, audience), "
                "dev_notes = COALESCE(?, dev_notes), updated_at = ? WHERE id = ? AND status = ?",
                (to_status, audience, dev_notes, now(), project_id, from_status),
            )
        return cur.rowcount == 1

    def add_usage(self, project_id: str, usage: dict[str, Any]) -> None:
        from .llm import Usage  # local import keeps db.py free of the SDK at import time

        with self._connect() as conn:
            row = conn.execute("SELECT usage_json FROM projects WHERE id = ?", (project_id,)).fetchone()
            if row is None:
                return
            total = Usage.from_dict(json.loads(row["usage_json"]))
            total.merge(Usage.from_dict(usage))
            conn.execute("UPDATE projects SET usage_json = ? WHERE id = ?", (json.dumps(total.to_dict()), project_id))

    def save_docs(
        self,
        project_id: str,
        *,
        docs: dict[str, Any],
        run_notes: list[dict[str, Any]],
        readme: str,
        flags: list[dict[str, Any]],
        page_flags: list[dict[str, Any]],
    ) -> None:
        """Store the docs and open them for review, in one step. A regenerate replaces any edits."""
        with self._connect() as conn:
            conn.execute(
                "UPDATE projects SET docs_json = ?, project_name = ?, run_notes_json = ?, readme_ai = ?, "
                "readme_text = ?, readme_edited = 0, flags_json = ?, page_flags_json = ?, status = 'ready', "
                "error = NULL, updated_at = ? WHERE id = ?",
                (json.dumps(docs), docs["project_name"], json.dumps(run_notes), readme, readme, json.dumps(flags),
                 json.dumps(page_flags), now(), project_id),
            )

    def update_readme(self, project_id: str, text: str, flags: list[dict[str, Any]]) -> bool:
        """The developer's edit. False if the project isn't ready (a regenerate started meanwhile)."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE projects SET readme_text = ?, flags_json = ?, "
                "readme_edited = CASE WHEN readme_ai = ? THEN 0 ELSE 1 END, updated_at = ? "
                "WHERE id = ? AND status = 'ready'",
                (text, json.dumps(flags), text, now(), project_id),
            )
        return cur.rowcount == 1

    def delete_project(self, project_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return cur.rowcount == 1
