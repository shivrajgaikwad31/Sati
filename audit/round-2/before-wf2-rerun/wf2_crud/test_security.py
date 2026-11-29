"""Security regression tests for the task tracker.

Run with: python -m unittest -v test_security

Tests marked @unittest.expectedFailure document open defects (see the
AppSec review). When a defect is fixed the test reports "unexpected
success"; remove the decorator then.
"""
from __future__ import annotations

import http.client
import inspect
import json
import logging
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from api import INDEX_PATH, create_server, make_handler
from tasks_repo import TaskRepository

API_LOGGER = logging.getLogger("tasks.api")


class _ServerCase(unittest.TestCase):
    """Starts a real server on an ephemeral loopback port per test."""

    repo_factory = staticmethod(lambda: TaskRepository(":memory:"))

    @classmethod
    def setUpClass(cls):
        cls._logger_was_disabled = API_LOGGER.disabled
        API_LOGGER.disabled = True  # keep expected stack traces out of test output

    @classmethod
    def tearDownClass(cls):
        API_LOGGER.disabled = cls._logger_was_disabled

    def setUp(self):
        self.repo = self.repo_factory()
        self.server = self._build_server(self.repo)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        close = getattr(self.repo, "close", None)
        if close:
            close()

    def _build_server(self, repo):
        return create_server(repo, "127.0.0.1", 0, log_requests=False)

    # -- helpers ---------------------------------------------------------
    def raw(self, method, path, body=None, headers=None, host=None):
        """Send a request with full control over headers. Returns (status, headers, body)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest(method, path, skip_host=host is not None,
                            skip_accept_encoding=True)
            if host is not None:
                conn.putheader("Host", host)
            for name, value in (headers or {}).items():
                conn.putheader(name, value)
            conn.endheaders(body)
            resp = conn.getresponse()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
        finally:
            conn.close()

    def json_request(self, method, path, payload, content_type="application/json"):
        body = json.dumps(payload).encode("utf-8")
        return self.raw(method, path, body,
                        {"Content-Type": content_type, "Content-Length": str(len(body))})

    def task_count(self):
        status, _, body = self.raw("GET", "/api/tasks")
        self.assertEqual(status, 200)
        return len(json.loads(body))


class CsrfAndCorsTests(_ServerCase):
    """Cross-site requests must not be able to change state or read data."""

    def test_form_urlencoded_post_rejected(self):
        body = b"title=pwned"
        status, _, _ = self.raw("POST", "/api/tasks", body, {
            "Content-Type": "application/x-www-form-urlencoded",
            "Content-Length": str(len(body)),
            "Origin": "https://evil.example",
        })
        self.assertEqual(status, 415)
        self.assertEqual(self.task_count(), 0)

    def test_text_plain_json_post_rejected(self):
        # A cross-site <form enctype="text/plain"> can produce a JSON-looking body.
        status, _, _ = self.json_request("POST", "/api/tasks", {"title": "pwned"},
                                         content_type="text/plain")
        self.assertEqual(status, 415)
        self.assertEqual(self.task_count(), 0)

    def test_multipart_post_rejected(self):
        body = b"--x\r\nContent-Disposition: form-data; name=title\r\n\r\npwned\r\n--x--\r\n"
        status, _, _ = self.raw("POST", "/api/tasks", body, {
            "Content-Type": "multipart/form-data; boundary=x",
            "Content-Length": str(len(body)),
        })
        self.assertEqual(status, 415)
        self.assertEqual(self.task_count(), 0)

    def test_no_cors_headers_granted_to_foreign_origin(self):
        for method, path in (("GET", "/api/tasks"), ("OPTIONS", "/api/tasks")):
            with self.subTest(method=method):
                _, headers, _ = self.raw(method, path, headers={"Origin": "https://evil.example"})
                self.assertNotIn("access-control-allow-origin", headers)
                self.assertNotIn("access-control-allow-credentials", headers)

    def test_preflight_not_granted_for_delete(self):
        self.json_request("POST", "/api/tasks", {"title": "keep me"})
        status, headers, _ = self.raw("OPTIONS", "/api/tasks/1", headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "DELETE",
        })
        self.assertFalse(200 <= status < 300 and "access-control-allow-methods" in headers)
        self.assertEqual(self.task_count(), 1)


class DnsRebindingTests(_ServerCase):
    """After DNS rebinding the attacker's page is same-origin, so the 415/CORS
    defences no longer help. Only Host-header validation stops it."""

    def test_foreign_host_header_rejected(self):
        status, _, _ = self.raw("GET", "/api/tasks", host="evil.example")
        self.assertIn(status, (400, 403, 421))

    def test_foreign_host_cannot_create(self):
        body = json.dumps({"title": "rebind"}).encode()
        self.raw("POST", "/api/tasks", body, {
            "Content-Type": "application/json", "Content-Length": str(len(body)),
        }, host=f"evil.example:{self.port}")
        self.assertEqual(self.task_count(), 0)

    def test_loopback_host_headers_accepted(self):
        for host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            with self.subTest(host=host):
                status, _, _ = self.raw("GET", "/api/tasks", host=host)
                self.assertEqual(status, 200)


class InjectionTests(_ServerCase):
    def test_sql_metacharacters_stored_literally(self):
        payloads = [
            "'); DROP TABLE tasks; --",
            "x' OR '1'='1",
            "\"; DELETE FROM tasks WHERE 1=1; --",
        ]
        for title in payloads:
            status, _, body = self.json_request("POST", "/api/tasks", {"title": title})
            self.assertEqual(status, 201)
            self.assertEqual(json.loads(body)["title"], title)
        status, _, body = self.raw("GET", "/api/tasks")
        self.assertEqual(status, 200)
        self.assertEqual([t["title"] for t in json.loads(body)], payloads)

    def test_sql_in_patch_title_stored_literally(self):
        self.json_request("POST", "/api/tasks", {"title": "a"})
        self.json_request("POST", "/api/tasks", {"title": "b"})
        evil = "z', done = 1 WHERE 1=1; --"
        status, _, body = self.json_request("PATCH", "/api/tasks/1", {"title": evil})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["title"], evil)
        _, _, body = self.raw("GET", "/api/tasks/2")
        self.assertEqual(json.loads(body), {"id": 2, "title": "b", "done": False})

    def test_non_numeric_ids_rejected(self):
        for path in ("/api/tasks/1%20OR%201=1", "/api/tasks/1;DROP", "/api/tasks/-1",
                     "/api/tasks/1.0", "/api/tasks/0x1", "/api/tasks/" + "9" * 19):
            with self.subTest(path=path):
                status, _, _ = self.raw("GET", path)
                self.assertEqual(status, 404)

    def test_column_injection_via_field_names_rejected(self):
        self.json_request("POST", "/api/tasks", {"title": "a"})
        status, _, _ = self.json_request("PATCH", "/api/tasks/1", {"id": 99})
        self.assertEqual(status, 400)
        status, _, _ = self.json_request("PATCH", "/api/tasks/1", {"title = 'x', id": "y"})
        self.assertEqual(status, 400)
        _, _, body = self.raw("GET", "/api/tasks/1")
        self.assertEqual(json.loads(body)["id"], 1)


class XssTests(_ServerCase):
    XSS = "<img src=x onerror=alert(1)><script>alert(2)</script>"

    def test_html_title_returned_as_json_not_html(self):
        status, headers, body = self.json_request("POST", "/api/tasks", {"title": self.XSS})
        self.assertEqual(status, 201)
        self.assertTrue(headers["content-type"].startswith("application/json"))
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(json.loads(body)["title"], self.XSS)

    def test_error_echoing_field_names_is_json(self):
        status, headers, _ = self.json_request("POST", "/api/tasks", {self.XSS: 1})
        self.assertEqual(status, 400)
        self.assertTrue(headers["content-type"].startswith("application/json"))
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")

    def test_frontend_uses_no_html_sinks(self):
        source = Path(INDEX_PATH).read_text(encoding="utf-8")
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write",
                     "eval(", "new Function", "setTimeout(\"", "setInterval(\""):
            with self.subTest(sink=sink):
                self.assertNotIn(sink, source)
        self.assertIn("textContent", source)


class PathTraversalTests(_ServerCase):
    def test_source_files_not_served(self):
        for path in ("/../api.py", "/api.py", "/tasks_repo.py", "/tasks.db",
                     "/index.html/../api.py", "/%2e%2e/api.py", "/api/tasks/../../api.py",
                     "/..%2f..%2fapi.py", "//etc/passwd"):
            with self.subTest(path=path):
                status, _, body = self.raw("GET", path)
                self.assertEqual(status, 404)
                self.assertNotIn(b"import", body)


class RequestLimitTests(_ServerCase):
    def test_oversized_body_rejected(self):
        body = b'{"title": "' + b"a" * (64 * 1024) + b'"}'
        status, _, resp = self.raw("POST", "/api/tasks", body, {
            "Content-Type": "application/json", "Content-Length": str(len(body)),
        })
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(resp)["error"]["code"], 413)
        self.assertEqual(self.task_count(), 0)

    def test_huge_declared_length_rejected_without_reading(self):
        status, _, _ = self.raw("POST", "/api/tasks", b"{}", {
            "Content-Type": "application/json", "Content-Length": str(10 ** 12),
        })
        self.assertEqual(status, 413)

    def test_bad_content_length_rejected(self):
        for value in ("abc", "-5", "1e3"):
            with self.subTest(value=value):
                status, _, _ = self.raw("POST", "/api/tasks", b"{}", {
                    "Content-Type": "application/json", "Content-Length": value,
                })
                self.assertIn(status, (400, 411))

    def test_deeply_nested_json_does_not_kill_server(self):
        body = b"[" * 50000
        status, headers, resp = self.raw("POST", "/api/tasks", body, {
            "Content-Type": "application/json", "Content-Length": str(len(body)),
        })
        self.assertGreaterEqual(status, 400)  # SEC-05: currently 500, should be 400
        self.assertIn("error", json.loads(resp))
        self.assertEqual(self.task_count(), 0)  # server still serving

    def test_oversized_title_rejected(self):
        status, _, _ = self.json_request("POST", "/api/tasks", {"title": "a" * 201})
        self.assertEqual(status, 400)

    def test_type_confusion_rejected(self):
        for payload in ({"title": ["a"]}, {"title": {"$ne": 1}}, {"title": "a", "done": "true"},
                        {"title": "a", "done": 1}, {"title": None}, ["title"], "title"):
            with self.subTest(payload=payload):
                status, _, _ = self.json_request("POST", "/api/tasks", payload)
                self.assertEqual(status, 400)
        self.assertEqual(self.task_count(), 0)

    @unittest.expectedFailure  # DEFECT SEC-02: no socket timeout -> slowloris holds threads forever
    def test_handler_has_socket_timeout(self):
        handler = make_handler(self.repo, log_requests=False)
        self.assertIsNotNone(handler.timeout)


class SecurityHeaderTests(_ServerCase):
    REQUIRED = {
        "x-content-type-options": "nosniff",
        "x-frame-options": "DENY",
        "cache-control": "no-store",
        "referrer-policy": "no-referrer",
    }

    def test_headers_on_json_html_and_errors(self):
        for method, path in (("GET", "/api/tasks"), ("GET", "/"), ("GET", "/nope"),
                             ("GET", "/api/tasks/999")):
            with self.subTest(path=path):
                _, headers, _ = self.raw(method, path)
                for name, value in self.REQUIRED.items():
                    self.assertEqual(headers.get(name), value, name)

    @unittest.expectedFailure  # DEFECT SEC-03: no Content-Security-Policy on index.html
    def test_index_has_csp(self):
        _, headers, _ = self.raw("GET", "/")
        csp = headers.get("content-security-policy", "")
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("connect-src 'self'", csp)


class _ExplodingRepo:
    def list(self):
        raise RuntimeError("SECRET-DB-PATH C:\\data\\tasks.db password=hunter2")


class ErrorLeakTests(_ServerCase):
    repo_factory = staticmethod(_ExplodingRepo)

    def _build_server(self, repo):
        return ThreadingHTTPServer(("127.0.0.1", 0), make_handler(repo, log_requests=False))

    def test_internal_error_does_not_leak_details(self):
        status, headers, body = self.raw("GET", "/api/tasks")
        self.assertEqual(status, 500)
        self.assertTrue(headers["content-type"].startswith("application/json"))
        self.assertNotIn(b"SECRET", body)
        self.assertNotIn(b"hunter2", body)
        self.assertNotIn(b"Traceback", body)
        self.assertEqual(json.loads(body), {"error": {"code": 500, "message": "Internal server error"}})


class BindDefaultTests(unittest.TestCase):
    def test_create_server_defaults_to_loopback(self):
        default = inspect.signature(create_server).parameters["host"].default
        self.assertEqual(default, "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
