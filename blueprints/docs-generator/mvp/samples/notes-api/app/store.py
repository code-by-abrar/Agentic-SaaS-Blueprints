import sqlite3
from contextlib import closing
from dataclasses import dataclass


@dataclass
class Note:
    id: int
    title: str
    body: str = ""


class NoteStore:
    """Keeps notes in a SQLite file."""

    def __init__(self, path: str):
        self.path = path
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS notes ("
                "id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '')"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def add(self, title: str, body: str = "") -> Note:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute("INSERT INTO notes (title, body) VALUES (?, ?)", (title, body))
        return Note(id=cur.lastrowid, title=title, body=body)

    def get(self, note_id: int) -> Note | None:
        """The note with this ID, or None."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT id, title, body FROM notes WHERE id = ?", (note_id,)).fetchone()
        return Note(*row) if row else None

    def list(self, limit: int = 50) -> list[Note]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT id, title, body FROM notes ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [Note(*row) for row in rows]

    def delete(self, note_id: int) -> bool:
        with closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        return cur.rowcount == 1
