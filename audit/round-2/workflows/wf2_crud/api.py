"""JSON API for tasks under /api/tasks, plus the static index.html (standard library only).

Run:  python api.py          (env: TASKS_DB=tasks.db, PORT=8000)
Binds to 127.0.0.1 only; there is no authentication.
"""

import json
import os
import re
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from tasks_repo import TaskRepository, validate_done, validate_title

COLLECTION_PATH = "/api/tasks"
ITEM_PATH = re.compile(r"/api/tasks/(\d+)")
INDEX_PATHS = ("/", "/index.html")
INDEX_FILE = Path(__file__).with_name("index.html")
MAX_BODY_BYTES = 64 * 1024
ALLOWED_FIELDS = {"title", "done"}
PAGE_CSP = (
    "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _parse_fields(body, required):
    """Validate a decoded JSON body; return a dict of validated fields."""
    if not isinstance(body, dict):
        raise ApiError(400, "request body must be a JSON object")
    unknown = set(body) - ALLOWED_FIELDS
    if unknown:
        raise ApiError(400, "unknown field(s): " + ", ".join(sorted(unknown)))
    missing = [name for name in required if name not in body]
    if missing:
        raise ApiError(400, "missing field(s): " + ", ".join(missing))
    try:
        fields = {}
        if "title" in body:
            fields["title"] = validate_title(body["title"])
        if "done" in body:
            fields["done"] = validate_done(body["done"])
    except ValueError as exc:
        raise ApiError(400, str(exc)) from None
    return fields


def make_handler(repo):
    class Handler(BaseHTTPRequestHandler):
        server_version = "TaskTracker/1.0"

        # ---- plumbing -------------------------------------------------
        def log_message(self, fmt, *args):
            if not getattr(self.server, "quiet", False):
                super().log_message(fmt, *args)

        def _send(self, status, body=b"", content_type=None, extra=None):
            self.send_response(status)
            if status != 204:
                self.send_header("Content-Type", content_type or "application/json")
                self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if status != 204 and self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, payload, extra=None):
            data = json.dumps(payload).encode("utf-8")
            self._send(status, data, "application/json; charset=utf-8", extra)

        def _read_json(self):
            ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if ctype != "application/json":
                raise ApiError(415, "Content-Type must be application/json")
            raw_length = self.headers.get("Content-Length")
            if raw_length is None:
                raise ApiError(411, "Content-Length required")
            try:
                length = int(raw_length)
            except ValueError:
                raise ApiError(400, "invalid Content-Length") from None
            if length < 0:
                raise ApiError(400, "invalid Content-Length")
            if length > MAX_BODY_BYTES:
                raise ApiError(413, "request body too large")
            try:
                return json.loads(self._body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, RecursionError):
                raise ApiError(400, "request body is not valid JSON") from None

        def _consume_body(self):
            """Read any small request body up front.

            Replying (415, 405, 404...) while the body is still unread makes the
            server close the socket with pending data, which resets the connection
            on Windows before the client can read the response.
            """
            self._body = b""
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return
            if 0 < length <= MAX_BODY_BYTES:
                self._body = self.rfile.read(length)

        def _dispatch(self):
            self._consume_body()
            path = urlsplit(self.path).path
            item = ITEM_PATH.fullmatch(path)
            if path == COLLECTION_PATH:
                routes, args = {"GET": self._list, "POST": self._create}, ()
            elif item:
                routes = {
                    "GET": self._get,
                    "PUT": self._replace,
                    "PATCH": self._patch,
                    "DELETE": self._delete,
                }
                args = (int(item.group(1)),)
            elif path in INDEX_PATHS:
                routes, args = {"GET": self._index}, ()
            else:
                return self._json(404, {"error": "not found"})
            handler = routes.get(self.command)
            if handler is None:
                return self._json(
                    405,
                    {"error": "method not allowed"},
                    {"Allow": ", ".join(routes)},
                )
            try:
                handler(*args)
            except ApiError as exc:
                self._json(exc.status, {"error": exc.message})
            except Exception:  # noqa: BLE001 - never leak internals to clients
                traceback.print_exc(file=sys.stderr)
                self._json(500, {"error": "internal server error"})

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _dispatch

        # ---- routes ---------------------------------------------------
        def _index(self):
            try:
                page = INDEX_FILE.read_bytes()
            except OSError:
                raise ApiError(404, "index.html not found") from None
            self._send(
                200, page, "text/html; charset=utf-8", {"Content-Security-Policy": PAGE_CSP}
            )

        def _list(self):
            self._json(200, repo.list())

        def _create(self):
            fields = _parse_fields(self._read_json(), required=("title",))
            task = repo.create(fields["title"], fields.get("done", False))
            self._json(201, task, {"Location": f"{COLLECTION_PATH}/{task['id']}"})

        def _get(self, task_id):
            self._json(200, self._require(repo.get(task_id)))

        def _replace(self, task_id):
            fields = _parse_fields(self._read_json(), required=("title", "done"))
            self._json(200, self._require(repo.update(task_id, **fields)))

        def _patch(self, task_id):
            fields = _parse_fields(self._read_json(), required=())
            if not fields:
                raise ApiError(400, "provide at least one of: title, done")
            self._json(200, self._require(repo.update(task_id, **fields)))

        def _delete(self, task_id):
            if not repo.delete(task_id):
                raise ApiError(404, "task not found")
            self._send(204)

        @staticmethod
        def _require(task):
            if task is None:
                raise ApiError(404, "task not found")
            return task

    return Handler


def create_server(repo, host="127.0.0.1", port=0, quiet=False):
    """Build (but do not start) a server. port=0 picks a free port."""
    server = ThreadingHTTPServer((host, port), make_handler(repo))
    server.daemon_threads = True
    server.quiet = quiet
    return server


def main():
    repo = TaskRepository(os.environ.get("TASKS_DB", "tasks.db"))
    server = create_server(repo, port=int(os.environ.get("PORT", "8000")))
    print(f"Serving on http://{server.server_address[0]}:{server.server_address[1]}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        repo.close()


if __name__ == "__main__":
    main()
