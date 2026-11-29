"""SQLite-backed repository for tasks (id, title, done).

Only the standard library is used. One connection is shared and every access
is serialised with a lock, so a single repository can safely back a
threaded HTTP server.
"""
from __future__ import annotations

import sqlite3
import threading
from dataclasses import asdict, dataclass
from typing import List, Optional

MAX_TITLE_LENGTH = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT    NOT NULL,
    done  INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1))
)
"""


@dataclass(frozen=True)
class Task:
    """Immutable task record."""

    id: int
    title: str
    done: bool

    def to_dict(self) -> dict:
        return asdict(self)


def validate_title(title: object) -> str:
    """Return the trimmed title or raise ValueError."""
    if not isinstance(title, str):
        raise ValueError("title must be a string")
    cleaned = title.strip()
    if not cleaned:
        raise ValueError("title must not be empty")
    if len(cleaned) > MAX_TITLE_LENGTH:
        raise ValueError(f"title must be at most {MAX_TITLE_LENGTH} characters")
    return cleaned


def validate_done(done: object) -> bool:
    """Return done as a bool or raise ValueError (0/1 and strings rejected)."""
    if not isinstance(done, bool):
        raise ValueError("done must be a boolean")
    return done


def _row_to_task(row: sqlite3.Row) -> Task:
    return Task(id=row["id"], title=row["title"], done=bool(row["done"]))


class TaskRepository:
    """CRUD access to the tasks table."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute(_SCHEMA)

    # -- lifecycle -------------------------------------------------------
    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "TaskRepository":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # -- CRUD ------------------------------------------------------------
    def create(self, title: str, done: bool = False) -> Task:
        clean_title = validate_title(title)
        clean_done = validate_done(done)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "INSERT INTO tasks (title, done) VALUES (?, ?)",
                (clean_title, int(clean_done)),
            )
        return Task(id=cursor.lastrowid, title=clean_title, done=clean_done)

    def get(self, task_id: int) -> Optional[Task]:
        with self._lock:
            return self._get_unlocked(task_id)

    def list(self) -> List[Task]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, done FROM tasks ORDER BY id"
            ).fetchall()
        return [_row_to_task(row) for row in rows]

    def update(
        self,
        task_id: int,
        *,
        title: Optional[str] = None,
        done: Optional[bool] = None,
    ) -> Optional[Task]:
        """Apply a partial update. Returns the updated task, or None if missing."""
        assignments = []
        params: list = []
        if title is not None:
            assignments.append("title = ?")
            params.append(validate_title(title))
        if done is not None:
            assignments.append("done = ?")
            params.append(int(validate_done(done)))

        with self._lock, self._conn:
            if assignments:
                # Column names come from the fixed list above, never from input.
                sql = f"UPDATE tasks SET {', '.join(assignments)} WHERE id = ?"
                self._conn.execute(sql, (*params, task_id))
            return self._get_unlocked(task_id)

    def delete(self, task_id: int) -> bool:
        """Delete a task. Returns True if a row was removed."""
        with self._lock, self._conn:
            cursor = self._conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        return cursor.rowcount > 0

    # -- internals -------------------------------------------------------
    def _get_unlocked(self, task_id: int) -> Optional[Task]:
        row = self._conn.execute(
            "SELECT id, title, done FROM tasks WHERE id = ?", (task_id,)
        ).fetchone()
        return _row_to_task(row) if row else None
