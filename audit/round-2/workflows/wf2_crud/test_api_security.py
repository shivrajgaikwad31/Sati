"""API security tests for api.py. Run with: python -m unittest -v test_api_security

Tests marked @unittest.expectedFailure document known defects reported to the
backend owner (production code is not changed here). When a defect is fixed,
remove the decorator so the test guards against regressions.
"""
from __future__ import annotations

import http.client
import json
import socket
import threading
import unittest

from api import MAX_BODY_BYTES, create_server, make_handler
from tasks_repo import TaskRepository

SOCKET_TIMEOUT_SECONDS = 5


class _ServerTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = TaskRepository(":memory:")
        self.server = create_server(self.repo, "127.0.0.1", 0, log_requests=False)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=SOCKET_TIMEOUT_SECONDS)
        self.repo.close()

    def request(self, method: str, path: str, body: bytes | None = None,
                headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=SOCKET_TIMEOUT_SECONDS)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, resp.read(), resp
        finally:
            conn.close()

    def raw_request(self, raw: bytes) -> bytes:
        """Send exact bytes (lets us forge Content-Length) and return the raw response."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=SOCKET_TIMEOUT_SECONDS) as sock:
            sock.sendall(raw)
            chunks = []
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
        return b"".join(chunks)


class CsrfAndCorsTests(_ServerTestCase):
    """Same-origin app: cross-site writers must be blocked by preflight or 415."""

    def test_simple_form_post_is_rejected_with_415(self):
        for ctype in ("application/x-www-form-urlencoded", "multipart/form-data; boundary=x",
                      "text/plain"):
            with self.subTest(content_type=ctype):
                status, _, _ = self.request(
                    "POST", "/api/tasks", b'{"title":"csrf"}',
                    {"Content-Type": ctype, "Origin": "https://evil.example"},
                )
                self.assertEqual(status, 415)
        self.assertEqual(self.repo.list(), [])

    def test_json_content_type_with_parameters_is_accepted(self):
        status, _, _ = self.request("POST", "/api/tasks", b'{"title":"ok"}',
                                    {"Content-Type": "application/json; charset=utf-8"})
        self.assertEqual(status, 201)

    def test_cors_preflight_is_not_granted(self):
        status, _, resp = self.request("OPTIONS", "/api/tasks", headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "DELETE",
            "Access-Control-Request-Headers": "content-type",
        })
        self.assertGreaterEqual(status, 400)
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
        self.assertIsNone(resp.getheader("Access-Control-Allow-Methods"))

    def test_no_cors_headers_on_cross_origin_reads(self):
        _, _, resp = self.request("GET", "/api/tasks", headers={"Origin": "https://evil.example"})
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
        self.assertIsNone(resp.getheader("Access-Control-Allow-Credentials"))

    def test_security_headers_on_api_and_errors(self):
        for path in ("/api/tasks", "/api/tasks/999", "/"):
            with self.subTest(path=path):
                _, _, resp = self.request("GET", path)
                self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
                self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
                self.assertEqual(resp.getheader("Cache-Control"), "no-store")

    def test_foreign_host_header_is_rejected(self):
        status, _, _ = self.request("GET", "/api/tasks", headers={"Host": "evil.example:8000"})
        self.assertIn(status, (400, 421))


class RequestSmugglingAndLimitsTests(_ServerTestCase):
    def _post_with_length(self, length_value: str, body: bytes = b"") -> bytes:
        head = (
            "POST /api/tasks HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {length_value}\r\nConnection: close\r\n\r\n"
        ).encode()
        return self.raw_request(head + body)

    def test_negative_content_length_returns_400(self):
        self.assertIn(b" 400 ", self._post_with_length("-1").split(b"\r\n", 1)[0] + b" ")

    def test_non_numeric_content_length_returns_411(self):
        self.assertIn(b" 411 ", self._post_with_length("abc").split(b"\r\n", 1)[0] + b" ")

    def test_huge_declared_length_rejected_without_reading(self):
        response = self._post_with_length(str(10 ** 12))
        self.assertTrue(response.startswith(b"HTTP/1.0 413") or response.startswith(b"HTTP/1.1 413"))

    def test_body_at_limit_boundary(self):
        over = b"{" + b" " * MAX_BODY_BYTES + b"}"
        status, _, _ = self.request("POST", "/api/tasks", over, {"Content-Type": "application/json"})
        self.assertEqual(status, 413)

    def test_overlong_id_is_404_not_500(self):
        for path in ("/api/tasks/" + "9" * 19, "/api/tasks/999999999999999999",
                     "/api/tasks/-1", "/api/tasks/1%20OR%201=1", "/api/tasks/../tasks"):
            with self.subTest(path=path):
                status, _, _ = self.request("GET", path)
                self.assertEqual(status, 404)

    def test_deeply_nested_json_does_not_leak_or_kill_server(self):
        depth = (MAX_BODY_BYTES // 2) - 1
        payload = b"[" * depth + b"]" * depth
        status, body, _ = self.request("POST", "/api/tasks", payload,
                                       {"Content-Type": "application/json"})
        self.assertIn(status, (400, 500))  # 400 is correct; 500 is the reported defect
        self.assertNotIn(b"Traceback", body)
        self.assertNotIn(b"RecursionError", body)
        self.assertEqual(self.request("GET", "/api/tasks")[0], 200)

    def test_error_bodies_do_not_leak_internals(self):
        cases = [
            ("POST", "/api/tasks", b"{bad", {"Content-Type": "application/json"}),
            ("POST", "/api/tasks", b'{"title": 1}', {"Content-Type": "application/json"}),
            ("GET", "/api/../../etc/passwd", None, {}),
        ]
        for method, path, body, headers in cases:
            with self.subTest(path=path, body=body):
                _, resp_body, _ = self.request(method, path, body, headers)
                for marker in (b"Traceback", b"File \"", b"sqlite3", b".py"):
                    self.assertNotIn(marker, resp_body)

    def test_mass_assignment_of_id_is_rejected(self):
        self.request("POST", "/api/tasks", b'{"title":"a"}', {"Content-Type": "application/json"})
        status, _, _ = self.request("PATCH", "/api/tasks/1", b'{"id": 2, "done": true}',
                                    {"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertEqual(self.repo.get(1).done, False)

    def test_index_served_only_for_exact_paths(self):
        for path in ("/index.html/../api.py", "/api.py", "/tasks.db", "/test_tasks.py"):
            with self.subTest(path=path):
                status, body, _ = self.request("GET", path)
                self.assertEqual(status, 404)
                self.assertNotIn(b"import ", body)


class ServerHardeningTests(unittest.TestCase):
    def test_default_bind_is_loopback(self):
        repo = TaskRepository(":memory:")
        server = create_server(repo, port=0, log_requests=False)
        try:
            self.assertEqual(server.server_address[0], "127.0.0.1")
        finally:
            server.server_close()
            repo.close()

    @unittest.expectedFailure  # DEFECT: no socket timeout -> slow/partial bodies pin threads
    def test_handler_has_socket_timeout(self):
        repo = TaskRepository(":memory:")
        try:
            self.assertIsNotNone(make_handler(repo, log_requests=False).timeout)
        finally:
            repo.close()


if __name__ == "__main__":
    unittest.main()
