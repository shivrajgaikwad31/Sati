"""SQLite-backed storage for tasks (standard library only)."""
import sqlite3
from contextlib import closing

MAX_TITLE_LENGTH = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT    NOT NULL,
    done  INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1))
)
"""


def _to_task(row):
    return {"id": row["id"], "title": row["title"], "done": bool(row["done"])}


def _clean_title(title):
    if not isinstance(title, str):
        raise ValueError("title must be a string")
    cleaned = title.strip()
    if not cleaned:
        raise ValueError("title must not be empty")
    if len(cleaned) > MAX_TITLE_LENGTH:
        raise ValueError(f"title must be at most {MAX_TITLE_LENGTH} characters")
    return cleaned


class TaskRepository:
    """CRUD operations for tasks. One short-lived connection per operation,
    so it is safe to share across server threads. Use a file path (not
    ':memory:', which would give each connection its own empty database)."""

    def __init__(self, db_path):
        self._db_path = str(db_path)
        with self._connect() as conn:
            conn.execute(_SCHEMA)

    def _connect(self):
        conn = sqlite3.connect(self._db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def create(self, title, done=False):
        title = _clean_title(title)
        if not isinstance(done, bool):
            raise ValueError("done must be a boolean")
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "INSERT INTO tasks (title, done) VALUES (?, ?)", (title, int(done))
            )
            return {"id": cur.lastrowid, "title": title, "done": done}

    def get(self, task_id):
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT id, title, done FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return _to_task(row) if row else None

    def list(self):
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT id, title, done FROM tasks ORDER BY id"
            ).fetchall()
        return [_to_task(r) for r in rows]

    def update(self, task_id, title=None, done=None):
        """Apply a partial update. Returns the updated task, or None if missing."""
        assignments, params = [], []
        if title is not None:
            assignments.append("title = ?")
            params.append(_clean_title(title))
        if done is not None:
            if not isinstance(done, bool):
                raise ValueError("done must be a boolean")
            assignments.append("done = ?")
            params.append(int(done))
        if not assignments:
            return self.get(task_id)
        # Column names above are fixed literals; values are parameterized.
        sql = f"UPDATE tasks SET {', '.join(assignments)} WHERE id = ?"
        with closing(self._connect()) as conn, conn:
            cur = conn.execute(sql, (*params, task_id))
            if cur.rowcount == 0:
                return None
        return self.get(task_id)

    def delete(self, task_id):
        """Returns True if a task was deleted, False if it did not exist."""
        with closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return cur.rowcount > 0
