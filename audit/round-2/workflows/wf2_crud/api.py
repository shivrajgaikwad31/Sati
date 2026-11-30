"""JSON API for tasks under /api/tasks, standard library only.

Run: python api.py [port]   (serves index.html at /)
"""
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tasks_repo import TaskRepository

INDEX_PATH = Path(__file__).with_name("index.html")
MAX_BODY = 64 * 1024
ITEM_RE = re.compile(r"^/api/tasks/(\d+)$")
COLLECTION = "/api/tasks"


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class Handler(BaseHTTPRequestHandler):
    repo = None  # set by make_server

    def log_message(self, *args):
        pass

    # --- helpers ---
    def _send(self, status, payload=None, content_type="application/json"):
        body = b"" if payload is None else (
            payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        )
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(400, "invalid Content-Length")
        if length <= 0:
            raise ApiError(400, "JSON body required")
        if length > MAX_BODY:
            raise ApiError(413, "body too large")
        try:
            data = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "invalid JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "JSON object required")
        return data

    def _dispatch(self):
        try:
            self._route(self.path.split("?", 1)[0])
        except ApiError as e:
            self._send(e.status, {"error": e.message})
        except ValueError as e:  # validation errors from the repository
            self._send(400, {"error": str(e)})
        except Exception:
            self._send(500, {"error": "internal server error"})

    def _route(self, path):
        if path in ("/", "/index.html"):
            if self.command not in ("GET", "HEAD"):
                raise ApiError(405, "method not allowed")
            self._send(200, INDEX_PATH.read_bytes(), "text/html; charset=utf-8")
        elif path == COLLECTION:
            self._collection()
        elif ITEM_RE.match(path):
            self._item(int(ITEM_RE.match(path).group(1)))
        else:
            raise ApiError(404, "not found")

    def _collection(self):
        if self.command == "GET":
            self._send(200, self.repo.list())
        elif self.command == "POST":
            data = self._read_json()
            if "title" not in data:
                raise ApiError(400, "title is required")
            task = self.repo.create(data["title"], data.get("done", False))
            self._send(201, task)
        else:
            raise ApiError(405, "method not allowed")

    def _item(self, task_id):
        if self.command == "GET":
            task = self.repo.get(task_id)
        elif self.command in ("PUT", "PATCH"):
            data = self._read_json()
            if self.command == "PUT" and not {"title", "done"} <= data.keys():
                raise ApiError(400, "PUT requires title and done")
            if self.command == "PUT" and None in (data["title"], data["done"]):
                raise ApiError(400, "title and done must not be null")
            task = self.repo.update(task_id, data.get("title"), data.get("done"))
        elif self.command == "DELETE":
            if not self.repo.delete(task_id):
                raise ApiError(404, "task not found")
            return self._send(204)
        else:
            raise ApiError(405, "method not allowed")
        if task is None:
            raise ApiError(404, "task not found")
        self._send(200, task)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = _dispatch

    def do_OPTIONS(self):
        self._dispatch()


def make_server(repo, host="127.0.0.1", port=8000):
    handler = type("BoundHandler", (Handler,), {"repo": repo})
    return ThreadingHTTPServer((host, port), handler)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    server = make_server(TaskRepository("tasks.db"), port=port)
    print(f"Serving on http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
