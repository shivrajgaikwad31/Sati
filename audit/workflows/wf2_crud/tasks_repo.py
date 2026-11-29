"""SQLite-backed task repository (stdlib only)."""
import sqlite3
import threading

MAX_TITLE = 200


def _clean_title(title):
    if not isinstance(title, str):
        raise ValueError("title must be a string")
    title = title.strip()
    if not 1 <= len(title) <= MAX_TITLE:
        raise ValueError("title must be 1-%d characters" % MAX_TITLE)
    return title


def _check_done(done):
    if not isinstance(done, bool):
        raise ValueError("done must be a boolean")
    return done


class TaskRepository:
    def __init__(self, path=":memory:"):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS tasks ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                "title TEXT NOT NULL,"
                "done INTEGER NOT NULL DEFAULT 0)"
            )

    @staticmethod
    def _row(row):
        return None if row is None else {
            "id": row["id"], "title": row["title"], "done": bool(row["done"])}

    def create(self, title, done=False):
        title, done = _clean_title(title), _check_done(done)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO tasks (title, done) VALUES (?, ?)", (title, int(done)))
            return {"id": cur.lastrowid, "title": title, "done": done}

    def get(self, task_id):
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._row(row)

    def list(self):
        with self._lock:
            rows = self._conn.execute("SELECT * FROM tasks ORDER BY id").fetchall()
        return [self._row(r) for r in rows]

    def update(self, task_id, title=None, done=None):
        """Partial update. Returns the updated task, or None if missing."""
        if title is not None:
            title = _clean_title(title)
        if done is not None:
            done = _check_done(done)
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return None
            new_title = row["title"] if title is None else title
            new_done = bool(row["done"]) if done is None else done
            self._conn.execute(
                "UPDATE tasks SET title = ?, done = ? WHERE id = ?",
                (new_title, int(new_done), task_id))
            return {"id": task_id, "title": new_title, "done": new_done}

    def delete(self, task_id):
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return cur.rowcount > 0

    def close(self):
        with self._lock:
            self._conn.close()
