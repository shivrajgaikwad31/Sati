"""JSON API for tasks plus the static frontend (standard library only).

Routes:
  GET    /                    -> index.html
  GET    /api/tasks           -> list (JSON array)
  POST   /api/tasks           -> create (201 + Location)
  GET    /api/tasks/<id>      -> fetch one
  PUT    /api/tasks/<id>      -> partial update
  PATCH  /api/tasks/<id>      -> partial update
  DELETE /api/tasks/<id>      -> 204
Errors: {"error": {"code": "...", "message": "..."}}
"""
import json
import logging
import os
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tasks_repo import MAX_TITLE_LENGTH, TaskRepository

LOG = logging.getLogger("tasks.api")
INDEX_PATH = Path(__file__).with_name("index.html")
MAX_BODY_BYTES = 64 * 1024
COLLECTION_PATH = "/api/tasks"
ITEM_RE = re.compile(r"^/api/tasks/(\d{1,18})$")
ALLOWED_FIELDS = {"title", "done"}


class ApiError(Exception):
    def __init__(self, status, code, message, headers=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers or {}


def validate_payload(payload, require_title):
    """Return a clean dict of fields; raise ApiError(400) on bad input."""
    if not isinstance(payload, dict):
        raise ApiError(400, "invalid_body", "Body must be a JSON object.")
    unknown = set(payload) - ALLOWED_FIELDS
    if unknown:
        raise ApiError(400, "unknown_field",
                       f"Unknown field(s): {', '.join(sorted(unknown))}.")
    if not payload:
        raise ApiError(400, "invalid_body", "Provide at least one of: title, done.")
    clean = {}
    if "title" in payload:
        title = payload["title"]
        if not isinstance(title, str) or not title.strip():
            raise ApiError(400, "invalid_title", "title must be a non-empty string.")
        if len(title.strip()) > MAX_TITLE_LENGTH:
            raise ApiError(400, "invalid_title",
                           f"title must be at most {MAX_TITLE_LENGTH} characters.")
        clean["title"] = title.strip()
    elif require_title:
        raise ApiError(400, "invalid_title", "title is required.")
    if "done" in payload:
        if not isinstance(payload["done"], bool):
            raise ApiError(400, "invalid_done", "done must be true or false.")
        clean["done"] = payload["done"]
    return clean


class TaskHandler(BaseHTTPRequestHandler):
    repo = None  # set by make_server
    server_version = "TaskTracker/1.0"

    # ---- plumbing -------------------------------------------------------
    def log_message(self, fmt, *args):
        LOG.info("%s - %s", self.address_string(), fmt % args)

    def _send(self, status, body=b"", content_type=None, headers=None):
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _send_json(self, status, data, headers=None):
        body = json.dumps(data).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", headers)

    def _send_error_json(self, err):
        self._send_json(err.status,
                        {"error": {"code": err.code, "message": err.message}},
                        err.headers)

    def _read_json(self):
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ApiError(400, "invalid_body", "Request body is required.")
        try:
            length = int(raw_length)
        except ValueError:
            raise ApiError(400, "invalid_body", "Invalid Content-Length.")
        if length < 0:
            raise ApiError(400, "invalid_body", "Invalid Content-Length.")
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            raise ApiError(413, "payload_too_large",
                           f"Body must be at most {MAX_BODY_BYTES} bytes.")
        self._body_consumed = True
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "invalid_json", "Body is not valid JSON.")

    # ---- dispatch -------------------------------------------------------
    def _drain_unread_body(self):
        """Consume a small unread request body before replying with an error.

        Replying without reading it can make Windows reset the connection
        before the client reads the response (ConnectionAbortedError).
        Oversized bodies are never read; the connection is closed instead.
        """
        if getattr(self, "_body_consumed", False):
            return
        self._body_consumed = True
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            return
        if 0 < length <= MAX_BODY_BYTES:
            self.rfile.read(length)
        elif length > MAX_BODY_BYTES:
            self.close_connection = True

    def _handle(self, method):
        self._body_consumed = False
        try:
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                return self._route_index(method)
            if path == COLLECTION_PATH:
                return self._route_collection(method)
            match = ITEM_RE.match(path)
            if match:
                return self._route_item(method, int(match.group(1)))
            raise ApiError(404, "not_found", "Not found.")
        except ApiError as err:
            self._drain_unread_body()
            self._send_error_json(err)
        except Exception:  # noqa: BLE001 - last-resort guard, details logged
            LOG.exception("Unhandled error for %s %s", method, self.path)
            self._send_error_json(ApiError(500, "internal_error",
                                           "Internal server error."))

    @staticmethod
    def _check_method(method, allowed):
        if method not in allowed:
            raise ApiError(405, "method_not_allowed", "Method not allowed.",
                           {"Allow": ", ".join(allowed)})

    def _route_index(self, method):
        self._check_method(method, ("GET",))
        try:
            body = INDEX_PATH.read_bytes()
        except OSError:
            raise ApiError(404, "not_found", "Frontend not found.")
        self._send(200, body, "text/html; charset=utf-8")

    def _route_collection(self, method):
        self._check_method(method, ("GET", "POST"))
        if method == "GET":
            return self._send_json(200, self.repo.list())
        fields = validate_payload(self._read_json(), require_title=True)
        task = self.repo.create(fields["title"], fields.get("done", False))
        self._send_json(201, task, {"Location": f"{COLLECTION_PATH}/{task['id']}"})

    def _route_item(self, method, task_id):
        self._check_method(method, ("GET", "PUT", "PATCH", "DELETE"))
        if method == "GET":
            return self._send_json(200, self._existing(task_id))
        if method == "DELETE":
            if not self.repo.delete(task_id):
                raise ApiError(404, "not_found", "Task not found.")
            return self._send(204)
        fields = validate_payload(self._read_json(), require_title=False)
        task = self.repo.update(task_id, **fields)
        if task is None:
            raise ApiError(404, "not_found", "Task not found.")
        self._send_json(200, task)

    def _existing(self, task_id):
        task = self.repo.get(task_id)
        if task is None:
            raise ApiError(404, "not_found", "Task not found.")
        return task

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_DELETE(self):
        self._handle("DELETE")


def make_server(repo, host="127.0.0.1", port=8000):
    """Build a server bound to (host, port); port 0 picks a free port."""
    handler = type("BoundTaskHandler", (TaskHandler,), {"repo": repo})
    return ThreadingHTTPServer((host, port), handler)


def main():
    logging.basicConfig(level=logging.INFO)
    db_path = os.environ.get("TASKS_DB", "tasks.db")
    port = int(os.environ.get("PORT", "8000"))
    server = make_server(TaskRepository(db_path), port=port)
    print(f"Serving on http://127.0.0.1:{server.server_address[1]}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
