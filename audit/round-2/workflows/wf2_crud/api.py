"""JSON API for tasks under /api/tasks, standard library only.

Routes
  GET    /                   -> index.html (same origin, so no CORS needed)
  GET    /api/tasks          -> 200 [task, ...]
  POST   /api/tasks          -> 201 task  (+ Location header)
  GET    /api/tasks/<id>     -> 200 task
  PATCH  /api/tasks/<id>     -> 200 task  (partial update; PUT is an alias)
  DELETE /api/tasks/<id>     -> 204

Errors use one shape: {"error": {"code": <status>, "message": "<text>"}}.

There is no authentication: the server binds to 127.0.0.1 by default and
must not be exposed beyond localhost without a security review.

Access control: every request must carry a Host header naming an allowed
host (loopback names by default, any port). Anything else gets 421. This
blocks DNS rebinding, where a hostile site re-points its own hostname at
127.0.0.1 and becomes "same origin" with the API.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import FrozenSet, Iterable, Optional, Tuple
from urllib.parse import urlsplit

from tasks_repo import TaskRepository, validate_done, validate_title

logger = logging.getLogger("tasks.api")

COLLECTION_PATH = "/api/tasks"
INDEX_PATH = Path(__file__).with_name("index.html")
MAX_BODY_BYTES = 64 * 1024
MAX_DRAIN_BYTES = 1024 * 1024  # upper bound on bytes discarded from rejected requests
ALLOWED_FIELDS = frozenset({"title", "done"})
_ITEM_PATH = re.compile(r"^/api/tasks/(\d{1,18})$")

COLLECTION_METHODS = ("GET", "POST")
ITEM_METHODS = ("GET", "PATCH", "PUT", "DELETE")

LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_WILDCARD_BIND = frozenset({"", "0.0.0.0", "::"})
_HOST_HEADER = re.compile(r"^(?:\[(?P<v6>[0-9a-fA-F:.]+)\]|(?P<name>[A-Za-z0-9.\-]+))(?::(?P<port>\d{1,5}))?$")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class ApiError(Exception):
    def __init__(self, status: HTTPStatus, message: str, headers: Optional[dict] = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.headers = headers or {}


# -- payload validation (pure functions, easy to unit test) ----------------
def _check_fields(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise ApiError(HTTPStatus.BAD_REQUEST, "Request body must be a JSON object")
    unknown = sorted(set(payload) - ALLOWED_FIELDS)
    if unknown:
        raise ApiError(HTTPStatus.BAD_REQUEST, f"Unknown field(s): {', '.join(unknown)}")
    return payload


def parse_create(payload: object) -> Tuple[str, bool]:
    data = _check_fields(payload)
    if "title" not in data:
        raise ApiError(HTTPStatus.BAD_REQUEST, "title is required")
    try:
        return validate_title(data["title"]), validate_done(data.get("done", False))
    except ValueError as exc:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from exc


def parse_update(payload: object) -> dict:
    data = _check_fields(payload)
    if not data:
        raise ApiError(HTTPStatus.BAD_REQUEST, "Provide at least one of: title, done")
    try:
        changes = {}
        if "title" in data:
            changes["title"] = validate_title(data["title"])
        if "done" in data:
            changes["done"] = validate_done(data["done"])
        return changes
    except ValueError as exc:
        raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from exc


def parse_host_header(value: Optional[str]) -> Optional[str]:
    """Return the lower-cased hostname from a Host header, or None if malformed."""
    if value is None:
        return None
    match = _HOST_HEADER.match(value.strip())
    if not match:
        return None
    host = match.group("v6") or match.group("name")
    return host.lower().rstrip(".")


def build_allowed_hosts(bind_host: str, extra: Iterable[str] = ()) -> FrozenSet[str]:
    """Loopback names, plus the bind address if it is specific, plus explicit extras.

    A wildcard bind (0.0.0.0 / ::) is never added: the names clients may use
    must then be listed explicitly via ``extra``.
    """
    allowed = set(LOOPBACK_HOSTS)
    bind = bind_host.strip().strip("[]").lower()
    if bind not in _WILDCARD_BIND:
        allowed.add(bind)
    allowed.update(h.strip().strip("[]").lower() for h in extra if h.strip())
    return frozenset(allowed)


def check_host(value: Optional[str], allowed_hosts: FrozenSet[str]) -> None:
    """Raise ApiError(421) unless the Host header names an allowed host."""
    host = parse_host_header(value)
    if host is None or host not in allowed_hosts:
        raise ApiError(HTTPStatus.MISDIRECTED_REQUEST, "Host not allowed")


def _method_not_allowed(allowed: Tuple[str, ...]) -> ApiError:
    return ApiError(
        HTTPStatus.METHOD_NOT_ALLOWED,
        "Method not allowed",
        {"Allow": ", ".join(allowed)},
    )


# -- HTTP handler -----------------------------------------------------------
def make_handler(repo: TaskRepository, index_path: Path = INDEX_PATH, log_requests: bool = True,
                 allowed_hosts: Optional[Iterable[str]] = None):
    """Build a request handler class bound to a repository.

    ``allowed_hosts`` defaults to the loopback names; requests whose Host
    header names anything else are rejected with 421.
    """
    hosts = frozenset(h.lower() for h in allowed_hosts) if allowed_hosts is not None else LOOPBACK_HOSTS

    class TaskHandler(BaseHTTPRequestHandler):
        server_version = "TaskTracker/1.0"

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

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            if log_requests:
                super().log_message(format, *args)

        # -- routing ------------------------------------------------------
        def _dispatch(self, method: str) -> None:
            self._body_consumed = False
            try:
                check_host(self.headers.get("Host"), hosts)
                self._route(method, urlsplit(self.path).path)
            except ApiError as exc:
                self._discard_unread_body()
                self._send_error(exc)
            except Exception:  # never leak internals to the client
                logger.exception("Unhandled error for %s %s", method, self.path)
                self._discard_unread_body()
                self._send_error(ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, "Internal server error"))

        def _discard_unread_body(self) -> None:
            """Drain a bounded unread body so closing the socket doesn't RST the client
            before it reads the error response."""
            if self._body_consumed:
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return
            if 0 < length <= MAX_DRAIN_BYTES:
                self.rfile.read(length)
            self._body_consumed = True

        def _route(self, method: str, path: str) -> None:
            if path in ("/", "/index.html"):
                if method != "GET":
                    raise _method_not_allowed(("GET",))
                return self._serve_index()

            normalized = path.rstrip("/")
            if normalized == COLLECTION_PATH:
                return self._handle_collection(method)

            match = _ITEM_PATH.match(normalized)
            if match:
                return self._handle_item(method, int(match.group(1)))

            raise ApiError(HTTPStatus.NOT_FOUND, "Not found")

        def _handle_collection(self, method: str) -> None:
            if method == "GET":
                return self._send_json(HTTPStatus.OK, [t.to_dict() for t in repo.list()])
            if method == "POST":
                title, done = parse_create(self._read_json())
                task = repo.create(title, done)
                return self._send_json(
                    HTTPStatus.CREATED,
                    task.to_dict(),
                    {"Location": f"{COLLECTION_PATH}/{task.id}"},
                )
            raise _method_not_allowed(COLLECTION_METHODS)

        def _handle_item(self, method: str, task_id: int) -> None:
            if method == "GET":
                task = repo.get(task_id)
            elif method in ("PATCH", "PUT"):
                task = repo.update(task_id, **parse_update(self._read_json()))
            elif method == "DELETE":
                if not repo.delete(task_id):
                    raise ApiError(HTTPStatus.NOT_FOUND, f"Task {task_id} not found")
                return self._send_empty(HTTPStatus.NO_CONTENT)
            else:
                raise _method_not_allowed(ITEM_METHODS)

            if task is None:
                raise ApiError(HTTPStatus.NOT_FOUND, f"Task {task_id} not found")
            return self._send_json(HTTPStatus.OK, task.to_dict())

        # -- request body -------------------------------------------------
        def _read_json(self) -> object:
            content_type = self.headers.get("Content-Type", "")
            if content_type.split(";")[0].strip().lower() != "application/json":
                raise ApiError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type must be application/json")
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                raise ApiError(HTTPStatus.LENGTH_REQUIRED, "Content-Length header is required") from None
            if length < 0:
                raise ApiError(HTTPStatus.BAD_REQUEST, "Invalid Content-Length")
            if length > MAX_BODY_BYTES:
                raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request body too large")
            raw = self.rfile.read(length)
            self._body_consumed = True
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
                raise ApiError(HTTPStatus.BAD_REQUEST, "Request body must be valid JSON") from None

        # -- responses ----------------------------------------------------
        def _send_bytes(self, status: HTTPStatus, body: bytes, content_type: str,
                        extra_headers: Optional[dict] = None) -> None:
            self.send_response(status)
            headers = {**SECURITY_HEADERS, **(extra_headers or {})}
            for name, value in headers.items():
                self.send_header(name, value)
            if body:
                self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _send_json(self, status: HTTPStatus, payload: object,
                       extra_headers: Optional[dict] = None) -> None:
            body = json.dumps(payload).encode("utf-8")
            self._send_bytes(status, body, "application/json; charset=utf-8", extra_headers)

        def _send_empty(self, status: HTTPStatus) -> None:
            self._send_bytes(status, b"", "")

        def _send_error(self, exc: ApiError) -> None:
            payload = {"error": {"code": int(exc.status), "message": exc.message}}
            self._send_json(exc.status, payload, exc.headers)

        def _serve_index(self) -> None:
            try:
                body = index_path.read_bytes()
            except OSError:
                raise ApiError(HTTPStatus.NOT_FOUND, "index.html not found") from None
            self._send_bytes(HTTPStatus.OK, body, "text/html; charset=utf-8")

    return TaskHandler


def create_server(repo: TaskRepository, host: str = "127.0.0.1", port: int = 8000,
                  log_requests: bool = True,
                  allowed_hosts: Iterable[str] = ()) -> ThreadingHTTPServer:
    handler = make_handler(repo, log_requests=log_requests,
                           allowed_hosts=build_allowed_hosts(host, allowed_hosts))
    return ThreadingHTTPServer((host, port), handler)


def main(argv: Optional[list] = None) -> None:
    parser = argparse.ArgumentParser(description="Task tracker API")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: localhost only)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default="tasks.db", help="SQLite database file")
    parser.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                        help="extra Host header name to accept (repeatable)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO)
    with TaskRepository(args.db) as repo:
        server = create_server(repo, args.host, args.port, allowed_hosts=args.allow_host)
        logger.info("Serving on http://%s:%d", args.host, args.port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            logger.info("Shutting down")
        finally:
            server.server_close()


if __name__ == "__main__":
    main()
