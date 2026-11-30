"""SQLite-backed task repository (standard library only)."""
import sqlite3
from contextlib import closing, contextmanager

MAX_ID = 2**63 - 1
MAX_TITLE = 200


def _validate_title(title):
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title must be a non-empty string")
    title = title.strip()
    if len(title) > MAX_TITLE:
        raise ValueError(f"title must be at most {MAX_TITLE} characters")
    return title


def _validate_done(done):
    if not isinstance(done, bool):
        raise ValueError("done must be a boolean")
    return done


def _row(row):
    return {"id": row[0], "title": row[1], "done": bool(row[2])}


class TaskRepository:
    """CRUD over a tasks table. Opens a short-lived connection per call."""

    def __init__(self, db_path):
        if str(db_path) == ":memory:":
            raise ValueError("':memory:' is unsupported (one connection per call)")
        self.db_path = str(db_path)
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS tasks ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "title TEXT NOT NULL, "
                "done INTEGER NOT NULL DEFAULT 0)"
            )

    @contextmanager
    def _connect(self):
        # sqlite3's own context manager only commits; closing() really closes.
        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                yield conn

    def create(self, title, done=False):
        title = _validate_title(title)
        done = _validate_done(done)
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO tasks (title, done) VALUES (?, ?)", (title, int(done))
            )
            return {"id": cur.lastrowid, "title": title, "done": done}

    def get(self, task_id):
        if not isinstance(task_id, int) or not 0 < task_id <= MAX_ID:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, title, done FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return _row(row) if row else None

    def list(self):
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, title, done FROM tasks ORDER BY id"
            ).fetchall()
        return [_row(r) for r in rows]

    def update(self, task_id, title=None, done=None):
        """Change only the given fields. Returns the task, or None if missing."""
        if title is not None:
            title = _validate_title(title)
        if done is not None:
            done = _validate_done(done)
        current = self.get(task_id)
        if current is None:
            return None
        new = {
            "id": task_id,
            "title": current["title"] if title is None else title,
            "done": current["done"] if done is None else done,
        }
        with self._connect() as conn:
            conn.execute(
                "UPDATE tasks SET title = ?, done = ? WHERE id = ?",
                (new["title"], int(new["done"]), task_id),
            )
        return new

    def delete(self, task_id):
        if not isinstance(task_id, int) or not 0 < task_id <= MAX_ID:
            return False
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return cur.rowcount > 0
