"""SQLite-backed storage for tasks (standard library only)."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import asdict, dataclass
from typing import Optional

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
    id: int
    title: str
    done: bool

    def to_dict(self) -> dict:
        return asdict(self)


def validate_title(title: object) -> str:
    """Return the cleaned title or raise ValueError."""
    if not isinstance(title, str):
        raise ValueError("title must be a string")
    cleaned = title.strip()
    if not cleaned:
        raise ValueError("title must not be empty")
    if len(cleaned) > MAX_TITLE_LENGTH:
        raise ValueError(f"title must be at most {MAX_TITLE_LENGTH} characters")
    return cleaned


def validate_done(done: object) -> bool:
    """Accept only real booleans (1/0/"true" are rejected)."""
    if not isinstance(done, bool):
        raise ValueError("done must be true or false")
    return done


def _validate_id(task_id: object) -> int:
    if isinstance(task_id, bool) or not isinstance(task_id, int):
        raise ValueError("id must be an integer")
    return task_id


def _row_to_task(row: tuple) -> Task:
    return Task(id=row[0], title=row[1], done=bool(row[2]))


class TaskRepository:
    """CRUD access to the tasks table.

    One connection is shared across threads (the HTTP server is threaded),
    so every operation is serialised with a lock.
    """

    def __init__(self, db_path: str = ":memory:") -> None:
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.execute(_SCHEMA)

    def create(self, title: object, done: object = False) -> Task:
        clean_title = validate_title(title)
        clean_done = validate_done(done)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO tasks (title, done) VALUES (?, ?)",
                (clean_title, int(clean_done)),
            )
            return Task(id=cur.lastrowid, title=clean_title, done=clean_done)

    def get(self, task_id: object) -> Optional[Task]:
        tid = _validate_id(task_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT id, title, done FROM tasks WHERE id = ?", (tid,)
            ).fetchone()
        return _row_to_task(row) if row else None

    def list(self) -> list[Task]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, done FROM tasks ORDER BY id"
            ).fetchall()
        return [_row_to_task(row) for row in rows]

    def update(
        self, task_id: object, title: object = None, done: object = None
    ) -> Optional[Task]:
        """Partially update a task. None means "leave unchanged".

        Returns the updated task, or None if it does not exist.
        """
        tid = _validate_id(task_id)
        assignments: list[str] = []
        params: list[object] = []
        if title is not None:
            assignments.append("title = ?")
            params.append(validate_title(title))
        if done is not None:
            assignments.append("done = ?")
            params.append(int(validate_done(done)))
        if not assignments:
            return self.get(tid)
        sql = f"UPDATE tasks SET {', '.join(assignments)} WHERE id = ?"
        with self._lock, self._conn:
            cur = self._conn.execute(sql, (*params, tid))
            if cur.rowcount == 0:
                return None
            row = self._conn.execute(
                "SELECT id, title, done FROM tasks WHERE id = ?", (tid,)
            ).fetchone()
        return _row_to_task(row)

    def delete(self, task_id: object) -> bool:
        tid = _validate_id(task_id)
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM tasks WHERE id = ?", (tid,))
        return cur.rowcount > 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "TaskRepository":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
