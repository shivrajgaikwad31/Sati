"""JSON API for tasks under /api/tasks, stdlib only. Also serves index.html at /."""
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tasks_repo import TaskRepository

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_BODY = 64 * 1024
ITEM_RE = re.compile(r"^/api/tasks/(\d+)$")


class Handler(BaseHTTPRequestHandler):
    repo = None  # set by make_server

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, payload=None, ctype="application/json"):
        body = b"" if payload is None else (
            payload if isinstance(payload, bytes) else json.dumps(payload).encode())
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _error(self, status, message):
        self._send(status, {"error": message})

    def _body(self):
        """Return parsed JSON object, or None after sending an error."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self._error(400, "invalid or too large body")
            return None
        try:
            data = json.loads(self.rfile.read(length) or b"")
        except (ValueError, UnicodeDecodeError):
            self._error(400, "body must be valid JSON")
            return None
        if not isinstance(data, dict):
            self._error(400, "body must be a JSON object")
            return None
        return data

    def _path(self):
        return self.path.split("?", 1)[0].rstrip("/") or "/"

    def do_GET(self):
        path = self._path()
        if path == "/":
            try:
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                return self._error(404, "not found")
        if path == "/api/tasks":
            return self._send(200, self.repo.list())
        m = ITEM_RE.match(path)
        if m:
            task = self.repo.get(int(m.group(1)))
            return self._send(200, task) if task else self._error(404, "task not found")
        self._error(404, "not found")

    def do_POST(self):
        if self._path() != "/api/tasks":
            return self._error(404, "not found")
        data = self._body()
        if data is None:
            return
        if "title" not in data:
            return self._error(400, "title is required")
        try:
            task = self.repo.create(data["title"], data.get("done", False))
        except ValueError as e:
            return self._error(400, str(e))
        self._send(201, task)

    def do_PATCH(self):
        m = ITEM_RE.match(self._path())
        if not m:
            return self._error(404, "not found")
        data = self._body()
        if data is None:
            return
        if not data or not set(data) <= {"title", "done"}:
            return self._error(400, "body must contain title and/or done only")
        try:
            task = self.repo.update(int(m.group(1)), data.get("title"), data.get("done"))
        except ValueError as e:
            return self._error(400, str(e))
        self._send(200, task) if task else self._error(404, "task not found")

    do_PUT = do_PATCH

    def do_DELETE(self):
        m = ITEM_RE.match(self._path())
        if not m:
            return self._error(404, "not found")
        if self.repo.delete(int(m.group(1))):
            self._send(204)
        else:
            self._error(404, "task not found")


def make_server(repo, host="127.0.0.1", port=8000):
    handler = type("BoundHandler", (Handler,), {"repo": repo})
    return ThreadingHTTPServer((host, port), handler)


if __name__ == "__main__":
    repo = TaskRepository(os.environ.get("TASKS_DB", os.path.join(HERE, "tasks.db")))
    server = make_server(repo, port=int(os.environ.get("PORT", "8000")))
    print("Serving on http://%s:%d" % server.server_address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        repo.close()
