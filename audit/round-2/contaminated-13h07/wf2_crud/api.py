"""JSON API for tasks under /api/tasks, plus index.html at "/".

Standard library only. Run:  python api.py [--host 127.0.0.1] [--port 8000] [--db tasks.db]

Routes
  GET    /               -> index.html
  GET    /api/tasks      -> 200 [task, ...]
  POST   /api/tasks      -> 201 task, Location: /api/tasks/<id>   body {title, done?}
  GET    /api/tasks/<id> -> 200 task
  PATCH  /api/tasks/<id> -> 200 task                              body {title?, done?}
  DELETE /api/tasks/<id> -> 204
Errors: {"error": "<message>"} with 400/404/405/413/415/500.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import BinaryIO, Optional
from urllib.parse import urlsplit

from tasks_repo import TaskRepository

MAX_BODY_BYTES = 64 * 1024
COLLECTION_PATH = "/api/tasks"
ITEM_PATH_RE = re.compile(r"^/api/tasks/([1-9][0-9]{0,17})$")
INDEX_PATH = Path(__file__).with_name("index.html")
CREATE_FIELDS = frozenset({"title", "done"})
UPDATE_FIELDS = frozenset({"title", "done"})
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


class ApiError(Exception):
    def __init__(self, status: HTTPStatus, message: str, allow: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.allow = allow


def method_not_allowed(allow: str) -> ApiError:
    return ApiError(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed", allow=allow)


def parse_json_body(
    content_type: Optional[str], content_length: Optional[str], rfile: BinaryIO
) -> dict:
    """Read and validate a JSON object request body."""
    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise ApiError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type must be application/json")
    try:
        length = int(content_length or "0")
    except ValueError:
        raise ApiError(HTTPStatus.BAD_REQUEST, "invalid Content-Length") from None
    if length <= 0:
        raise ApiError(HTTPStatus.BAD_REQUEST, "request body is required")
    if length > MAX_BODY_BYTES:
        raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request body too large")
    raw = rfile.read(length)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        # ValueError covers JSONDecodeError and over-long integer literals.
        raise ApiError(HTTPStatus.BAD_REQUEST, "body must be valid JSON") from None
    if not isinstance(payload, dict):
        raise ApiError(HTTPStatus.BAD_REQUEST, "body must be a JSON object")
    return payload


def reject_unknown_fields(payload: dict, allowed: frozenset) -> None:
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"unknown field(s): {', '.join(unknown)}")


def make_handler(repo: TaskRepository, quiet: bool = False) -> type:
    """Build a request handler class bound to the given repository."""

    class TaskHandler(BaseHTTPRequestHandler):
        server_version = "TasksAPI/1.0"

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PATCH(self) -> None:
            self._dispatch("PATCH")

        def do_PUT(self) -> None:
            self._dispatch("PUT")

        def do_DELETE(self) -> None:
            self._dispatch("DELETE")

        def log_message(self, format: str, *args: object) -> None:
            if not quiet:
                super().log_message(format, *args)

        # ---- dispatch -------------------------------------------------

        def _dispatch(self, method: str) -> None:
            # Always consume a (bounded) body first so error responses never
            # leave unread bytes on the socket (avoids TCP resets on close).
            self._raw_body = self._consume_body()
            try:
                self._route(method)
            except ApiError as err:
                extra = {"Allow": err.allow} if err.allow else {}
                self._send_json(err.status, {"error": err.message}, extra)
            except Exception:  # noqa: BLE001 - last-resort guard, never leak details
                traceback.print_exc()
                self.log_error("unhandled error for %s %s", method, self.path)
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "internal server error"})

        def _route(self, method: str) -> None:
            path = urlsplit(self.path).path
            if path != "/" and path.endswith("/"):
                path = path.rstrip("/")
            if path in ("/", "/index.html"):
                return self._index(method)
            if path == COLLECTION_PATH:
                return self._collection(method)
            match = ITEM_PATH_RE.match(path)
            if match:
                return self._item(method, int(match.group(1)))
            raise ApiError(HTTPStatus.NOT_FOUND, "not found")

        # ---- resources ------------------------------------------------

        def _index(self, method: str) -> None:
            if method != "GET":
                raise method_not_allowed("GET")
            try:
                body = INDEX_PATH.read_bytes()
            except OSError:
                raise ApiError(HTTPStatus.NOT_FOUND, "index.html not found") from None
            self._send(HTTPStatus.OK, body, "text/html; charset=utf-8")

        def _collection(self, method: str) -> None:
            if method == "GET":
                tasks = [task.to_dict() for task in repo.list()]
                return self._send_json(HTTPStatus.OK, tasks)
            if method == "POST":
                payload = self._read_body(CREATE_FIELDS)
                if "title" not in payload:
                    raise ApiError(HTTPStatus.BAD_REQUEST, "title is required")
                task = self._validated(lambda: repo.create(payload["title"], payload.get("done", False)))
                location = {"Location": f"{COLLECTION_PATH}/{task.id}"}
                return self._send_json(HTTPStatus.CREATED, task.to_dict(), location)
            raise method_not_allowed("GET, POST")

        def _item(self, method: str, task_id: int) -> None:
            if method == "GET":
                task = repo.get(task_id)
            elif method == "PATCH":
                payload = self._read_body(UPDATE_FIELDS)
                if not payload:
                    raise ApiError(HTTPStatus.BAD_REQUEST, "provide title and/or done")
                for field in UPDATE_FIELDS & payload.keys():
                    if payload[field] is None:
                        raise ApiError(HTTPStatus.BAD_REQUEST, f"{field} must not be null")
                task = self._validated(
                    lambda: repo.update(task_id, title=payload.get("title"), done=payload.get("done"))
                )
            elif method == "DELETE":
                if not repo.delete(task_id):
                    raise ApiError(HTTPStatus.NOT_FOUND, "task not found")
                return self._send(HTTPStatus.NO_CONTENT, b"", None)
            else:
                raise method_not_allowed("GET, PATCH, DELETE")
            if task is None:
                raise ApiError(HTTPStatus.NOT_FOUND, "task not found")
            self._send_json(HTTPStatus.OK, task.to_dict())

        # ---- helpers --------------------------------------------------

        @staticmethod
        def _validated(operation):
            try:
                return operation()
            except ValueError as err:
                raise ApiError(HTTPStatus.BAD_REQUEST, str(err)) from None

        def _consume_body(self) -> bytes:
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                return b""
            if 0 < length <= MAX_BODY_BYTES:
                return self.rfile.read(length)
            return b""

        def _read_body(self, allowed: frozenset) -> dict:
            payload = parse_json_body(
                self.headers.get("Content-Type"),
                self.headers.get("Content-Length"),
                io.BytesIO(self._raw_body),
            )
            reject_unknown_fields(payload, allowed)
            return payload

        def _send_json(self, status: HTTPStatus, data: object, extra: Optional[dict] = None) -> None:
            body = json.dumps(data).encode("utf-8")
            headers = {"Cache-Control": "no-store", **(extra or {})}
            self._send(status, body, "application/json; charset=utf-8", headers)

        def _send(self, status: HTTPStatus, body: bytes, content_type: Optional[str],
                  extra: Optional[dict] = None) -> None:
            self.send_response(status)
            if content_type:
                self.send_header("Content-Type", content_type)
            if status != HTTPStatus.NO_CONTENT:
                self.send_header("Content-Length", str(len(body)))
            for name, value in {**SECURITY_HEADERS, **(extra or {})}.items():
                self.send_header(name, value)
            self.end_headers()
            if body:
                self.wfile.write(body)

    return TaskHandler


def make_server(host: str, port: int, repo: TaskRepository, quiet: bool = False) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(repo, quiet=quiet))


def main(argv: Optional[list] = None) -> None:
    parser = argparse.ArgumentParser(description="Task tracker JSON API")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: localhost only)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default="tasks.db", help="SQLite database file")
    args = parser.parse_args(argv)

    with TaskRepository(args.db) as repo:
        server = make_server(args.host, args.port, repo)
        print(f"Serving on http://{args.host}:{server.server_address[1]}/")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
