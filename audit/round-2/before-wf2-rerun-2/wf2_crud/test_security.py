"""Security regression tests for the task tracker (AppSec review).

Two kinds of test live here:
  * Guards: pass today; they lock in existing protections.
  * Known defects: decorated with @unittest.expectedFailure. Each one documents a
    finding from the AppSec review. When the production fix lands, the test
    becomes an "unexpected success" (which fails the run on Python 3.11+), so
    remove the decorator at that point.
"""

import contextlib
import http.client
import io
import json
import re
import threading
import unittest
from pathlib import Path

from api import create_server, make_handler
from tasks_repo import TaskRepository

INDEX_HTML = Path(__file__).with_name("index.html")
FORM_CONTENT_TYPES = (
    "text/plain",
    "application/x-www-form-urlencoded",
    "multipart/form-data; boundary=x",
)


class _ServerMixin:
    def setUp(self):
        self.repo = TaskRepository(":memory:")
        self.server = create_server(self.repo, port=0, quiet=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.repo.close()

    def call(self, method, path, body=None, raw=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            payload = raw if raw is not None else (
                json.dumps(body).encode() if body is not None else None
            )
            hdrs = {"Content-Type": "application/json"} if payload is not None else {}
            hdrs.update(headers or {})
            conn.request(method, path, body=payload, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            ctype = resp.getheader("Content-Type") or ""
            parsed = json.loads(data) if data and "json" in ctype else data
            return resp.status, resp, parsed
        finally:
            conn.close()

    def make(self, title="t"):
        status, _, task = self.call("POST", "/api/tasks", {"title": title})
        self.assertEqual(status, 201)
        return task


# --------------------------------------------------------------------------
# Guards (expected to pass)
# --------------------------------------------------------------------------
class InjectionGuards(_ServerMixin, unittest.TestCase):
    def test_sql_metacharacters_are_stored_verbatim(self):
        title = "x'); DROP TABLE tasks; --"
        task = self.make(title)
        self.assertEqual(task["title"], title)
        self.make("still works")
        self.assertEqual(len(self.repo.list()), 2)

    def test_sql_injection_in_path_is_not_routed(self):
        for path in ("/api/tasks/1%20OR%201=1", "/api/tasks/1;DELETE", "/api/tasks/1'"):
            with self.subTest(path=path):
                self.assertEqual(self.call("GET", path)[0], 404)

    def test_reflected_error_text_is_json_not_html(self):
        status, resp, data = self.call(
            "POST", "/api/tasks", {"title": "x", "<img src=x onerror=alert(1)>": 1}
        )
        self.assertEqual(status, 400)
        self.assertTrue(resp.getheader("Content-Type").startswith("application/json"))
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        self.assertIn("error", data)


class CsrfGuards(_ServerMixin, unittest.TestCase):
    """Cross-site writes are blocked because the API only accepts application/json
    (which forces a CORS preflight) and never answers preflights."""

    def test_form_encodable_content_types_are_rejected_on_every_write(self):
        task = self.make("a")
        writes = (
            ("POST", "/api/tasks", b'{"title":"evil"}'),
            ("PUT", f"/api/tasks/{task['id']}", b'{"title":"evil","done":true}'),
            ("PATCH", f"/api/tasks/{task['id']}", b'{"title":"evil"}'),
        )
        for method, path, raw in writes:
            for ctype in FORM_CONTENT_TYPES:
                with self.subTest(method=method, ctype=ctype):
                    status, _, _ = self.call(
                        method, path, raw=raw, headers={"Content-Type": ctype}
                    )
                    self.assertEqual(status, 415)
        self.assertEqual(self.repo.list(), [task])

    def test_preflight_is_not_granted(self):
        status, resp, _ = self.call(
            "OPTIONS",
            "/api/tasks",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "DELETE",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        self.assertGreaterEqual(status, 400)
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))

    def test_no_cors_headers_on_reads(self):
        self.make("secret")
        _, resp, _ = self.call("GET", "/api/tasks", headers={"Origin": "https://evil.example"})
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
        self.assertIsNone(resp.getheader("Access-Control-Allow-Credentials"))


class StaticFileGuards(_ServerMixin, unittest.TestCase):
    def test_source_files_and_traversal_are_not_served(self):
        paths = (
            "/api.py",
            "/tasks_repo.py",
            "/tasks.db",
            "/../api.py",
            "/index.html/../api.py",
            "/%2e%2e/api.py",
            "//api.py",
        )
        for path in paths:
            with self.subTest(path=path):
                status, _, data = self.call("GET", path)
                self.assertEqual(status, 404)
                self.assertNotIn(b"import", data if isinstance(data, bytes) else b"")

    def test_page_cannot_be_framed(self):
        _, resp, _ = self.call("GET", "/")
        self.assertIn("frame-ancestors 'none'", resp.getheader("Content-Security-Policy"))

    def test_responses_are_not_cached(self):
        self.make("a")
        _, resp, _ = self.call("GET", "/api/tasks")
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")


class FrontendXssGuards(unittest.TestCase):
    """Static checks: the page must never turn task data into markup or code."""

    DANGEROUS_SINKS = (
        r"\.innerHTML\b",
        r"\.outerHTML\b",
        r"insertAdjacentHTML",
        r"document\.write",
        r"\beval\s*\(",
        r"new\s+Function\s*\(",
        r"setTimeout\s*\(\s*['\"]",
        r"setInterval\s*\(\s*['\"]",
        r"createContextualFragment",
        r"\.srcdoc\b",
    )

    def setUp(self):
        self.source = INDEX_HTML.read_text(encoding="utf-8")

    def test_no_html_or_code_injection_sinks(self):
        for pattern in self.DANGEROUS_SINKS:
            with self.subTest(sink=pattern):
                self.assertIsNone(re.search(pattern, self.source))

    def test_titles_are_rendered_with_text_content(self):
        self.assertIn("title.textContent = t.title", self.source)

    def test_fetch_targets_same_origin_relative_api(self):
        self.assertIn('var API = "/api/tasks"', self.source)
        self.assertNotRegex(self.source, r"https?://")

    def test_no_third_party_scripts(self):
        self.assertNotRegex(self.source, r"<script[^>]+src=")


# --------------------------------------------------------------------------
# Known defects from the AppSec review (fail today, by design)
# --------------------------------------------------------------------------
class KnownDefects(_ServerMixin, unittest.TestCase):
    @unittest.expectedFailure
    def test_sec1_foreign_host_header_is_rejected_dns_rebinding(self):
        """SEC-1 (HIGH): no Host allow-list. A page on attacker.example whose DNS
        rebinds to 127.0.0.1 becomes same-origin and can read/modify/delete tasks."""
        self.make("private")
        status, _, data = self.call("GET", "/api/tasks", headers={"Host": "attacker.example"})
        self.assertIn(status, (400, 403, 421))
        self.assertNotIn("private", json.dumps(data) if not isinstance(data, bytes) else "")

    @unittest.expectedFailure
    def test_sec1_foreign_host_cannot_write(self):
        task = self.make("keep me")
        status, _, _ = self.call(
            "DELETE",
            f"/api/tasks/{task['id']}",
            headers={"Host": f"attacker.example:{self.port}"},
        )
        self.assertIn(status, (400, 403, 421))
        self.assertEqual(self.repo.get(task["id"]), task)

    @unittest.expectedFailure
    def test_sec2_handler_has_socket_timeout(self):
        """SEC-2 (MEDIUM): Handler.timeout is None, so a client that sends a large
        Content-Length and stalls pins a thread forever (slowloris)."""
        self.assertIsNotNone(make_handler(self.repo).timeout)

    @unittest.expectedFailure
    def test_sec3_oversized_numeric_id_is_404_not_500(self):
        """SEC-3 (LOW): ids beyond SQLite INTEGER raise OverflowError -> 500."""
        with contextlib.redirect_stderr(io.StringIO()):
            status, _, data = self.call("GET", "/api/tasks/" + "9" * 30)
        self.assertEqual(status, 404)
        self.assertEqual(data, {"error": "task not found"})

    @unittest.expectedFailure
    def test_sec4_deeply_nested_json_is_400_not_500(self):
        """SEC-4 (LOW): RecursionError from json.loads is not a ValueError -> 500."""
        with contextlib.redirect_stderr(io.StringIO()):
            status, _, _ = self.call("POST", "/api/tasks", raw=b"[" * 60000)
        self.assertEqual(status, 400)

    @unittest.expectedFailure
    def test_sec5_server_header_does_not_disclose_python_version(self):
        """SEC-5 (LOW): BaseHTTPRequestHandler appends 'Python/3.x' to Server."""
        _, resp, _ = self.call("GET", "/api/tasks")
        self.assertNotIn("Python", resp.getheader("Server") or "")

    @unittest.expectedFailure
    def test_sec6_csp_does_not_allow_inline_script(self):
        """SEC-6 (LOW, hardening): script-src 'unsafe-inline' voids CSP as an XSS
        backstop. Use a sha256 hash of the inline script instead."""
        _, resp, _ = self.call("GET", "/")
        csp = resp.getheader("Content-Security-Policy")
        script_src = re.search(r"script-src([^;]*)", csp).group(1)
        self.assertNotIn("'unsafe-inline'", script_src)


class InternalErrorDoesNotLeak(_ServerMixin, unittest.TestCase):
    def test_500_body_is_generic(self):
        with contextlib.redirect_stderr(io.StringIO()):
            status, _, data = self.call("POST", "/api/tasks", raw=b"[" * 60000)
        if status == 500:
            self.assertEqual(data, {"error": "internal server error"})
        else:
            self.assertEqual(status, 400)
            self.assertNotIn("Traceback", json.dumps(data))


if __name__ == "__main__":
    unittest.main()
