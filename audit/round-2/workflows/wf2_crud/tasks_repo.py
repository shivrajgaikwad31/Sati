"""SQLite-backed storage for tasks (standard library only)."""

import sqlite3
import threading

MAX_TITLE_LENGTH = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT    NOT NULL,
    done  INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1))
)
"""


def validate_title(title):
    """Return the trimmed title or raise ValueError."""
    if not isinstance(title, str):
        raise ValueError("title must be a string")
    cleaned = title.strip()
    if not cleaned:
        raise ValueError("title must not be empty")
    if len(cleaned) > MAX_TITLE_LENGTH:
        raise ValueError(f"title must be at most {MAX_TITLE_LENGTH} characters")
    return cleaned


def validate_done(done):
    """Accept only real booleans (1, 0, "true" are rejected)."""
    if not isinstance(done, bool):
        raise ValueError("done must be a boolean")
    return done


def _to_task(row):
    return {"id": row[0], "title": row[1], "done": bool(row[2])}


class TaskRepository:
    """CRUD operations over a single shared SQLite connection guarded by a lock."""

    def __init__(self, db_path=":memory:"):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        with self._lock, self._conn:
            self._conn.execute(_SCHEMA)

    def create(self, title, done=False):
        title = validate_title(title)
        done = validate_done(done)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO tasks (title, done) VALUES (?, ?)", (title, int(done))
            )
            return {"id": cur.lastrowid, "title": title, "done": done}

    def get(self, task_id):
        with self._lock:
            row = self._conn.execute(
                "SELECT id, title, done FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return _to_task(row) if row else None

    def list(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, done FROM tasks ORDER BY id"
            ).fetchall()
        return [_to_task(r) for r in rows]

    def update(self, task_id, title=None, done=None):
        """Change only the supplied fields. Returns the new task, or None if missing."""
        new_title = validate_title(title) if title is not None else None
        new_done = validate_done(done) if done is not None else None
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT id, title, done FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            if row is None:
                return None
            current = _to_task(row)
            updated = {
                "id": current["id"],
                "title": current["title"] if new_title is None else new_title,
                "done": current["done"] if new_done is None else new_done,
            }
            self._conn.execute(
                "UPDATE tasks SET title = ?, done = ? WHERE id = ?",
                (updated["title"], int(updated["done"]), task_id),
            )
            return updated

    def delete(self, task_id):
        """Returns True if a row was removed."""
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return cur.rowcount > 0

    def close(self):
        with self._lock:
            self._conn.close()
