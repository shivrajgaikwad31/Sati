"""Security tests for the task tracker (AppSec review).

Tests marked ``@unittest.expectedFailure`` document OPEN DEFECTS in production
code. They pass the suite while the defect exists and turn into an "unexpected
success" (which fails the run) once fixed, so remove the decorator with the fix.

All servers bind to 127.0.0.1 on an OS-assigned port; nothing leaves loopback.
"""

import http.client
import json
import re
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

import api
from api import MAX_BODY_BYTES, make_handler, make_server
from tasks_repo import TaskRepository

INDEX_HTML = Path(__file__).with_name("index.html")


class _ServerCase(unittest.TestCase):
    """Starts a loopback server around ``self.make_repo()``."""

    def make_repo(self):
        return TaskRepository(":memory:")

    def setUp(self):
        self.repo = self.make_repo()
        self.server = make_server("127.0.0.1", 0, self.repo, quiet=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        if hasattr(self.repo, "close"):
            self.repo.close()

    def request(self, method, path, raw=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=raw, headers=headers or {})
            resp = conn.getresponse()
            payload = resp.read()
        finally:
            conn.close()
        return resp, payload

    def post_json(self, path, obj, headers=None):
        merged = {"Content-Type": "application/json", **(headers or {})}
        return self.request("POST", path, json.dumps(obj).encode("utf-8"), merged)


# --------------------------------------------------------------------------
# Regression locks: behaviour that is currently secure and must stay so.
# --------------------------------------------------------------------------


class CrossOriginTest(_ServerCase):
    def test_simple_request_csrf_with_text_plain_is_rejected(self):
        # A cross-site <form>/no-cors fetch can only send "simple" content types.
        for ctype in ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data"]:
            with self.subTest(ctype=ctype):
                resp, _ = self.request("POST", "/api/tasks", b'{"title":"pwn"}',
                                       {"Content-Type": ctype, "Origin": "https://evil.example"})
                self.assertEqual(resp.status, 415)
        self.assertEqual(self.repo.list(), [])

    def test_no_cors_headers_are_ever_granted(self):
        origin = {"Origin": "https://evil.example"}
        resp, _ = self.request("GET", "/api/tasks", headers=origin)
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
        resp, _ = self.request("OPTIONS", "/api/tasks", headers={
            **origin, "Access-Control-Request-Method": "DELETE",
        })
        self.assertGreaterEqual(resp.status, 400, "preflight must not succeed")
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
        self.assertIsNone(resp.getheader("Access-Control-Allow-Methods"))


class HeadersAndContentTypeTest(_ServerCase):
    def test_index_has_anti_framing_and_nosniff(self):
        resp, _ = self.request("GET", "/")
        self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")

    def test_reflected_field_names_are_served_as_json_not_html(self):
        resp, body = self.post_json("/api/tasks", {"title": "a", "<script>alert(1)</script>": 1})
        self.assertEqual(resp.status, 400)
        self.assertTrue(resp.getheader("Content-Type").startswith("application/json"))
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        self.assertIsInstance(json.loads(body)["error"], str)

    def test_api_responses_are_not_cached(self):
        resp, _ = self.request("GET", "/api/tasks")
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")


class InjectionTest(_ServerCase):
    def test_sql_injection_payloads_are_stored_literally(self):
        payloads = ["'); DROP TABLE tasks; --", "x' OR '1'='1", "\" ; DELETE FROM tasks; --"]
        for p in payloads:
            resp, body = self.post_json("/api/tasks", {"title": p})
            self.assertEqual(resp.status, 201, body)
            self.assertEqual(json.loads(body)["title"], p.strip())
        self.assertEqual([t.title for t in self.repo.list()], [p.strip() for p in payloads])

    def test_injection_in_path_id_is_not_routed(self):
        for path in ["/api/tasks/1%20OR%201=1", "/api/tasks/1;DROP", "/api/tasks/-1", "/api/tasks/1e3"]:
            with self.subTest(path=path):
                resp, _ = self.request("GET", path)
                self.assertEqual(resp.status, 404)


class PathTraversalTest(_ServerCase):
    def test_source_files_are_not_served(self):
        for path in ["/api.py", "/../api.py", "/%2e%2e/api.py", "/index.html/../api.py",
                     "/tasks.db", "/..%2ftasks_repo.py", "//etc/passwd"]:
            with self.subTest(path=path):
                resp, body = self.request("GET", path)
                self.assertEqual(resp.status, 404)
                self.assertNotIn(b"import", body)


class BodyLimitTest(_ServerCase):
    def test_declared_oversized_body_is_rejected_end_to_end(self):
        resp, _ = self.request("POST", "/api/tasks", b"{}", {
            "Content-Type": "application/json", "Content-Length": str(MAX_BODY_BYTES + 1),
        })
        self.assertEqual(resp.status, 413)
        self.assertEqual(self.repo.list(), [])

    def test_negative_content_length_is_rejected(self):
        resp, _ = self.request("POST", "/api/tasks", b"", {
            "Content-Type": "application/json", "Content-Length": "-5",
        })
        self.assertEqual(resp.status, 400)


class _ExplodingRepo:
    def list(self):
        raise RuntimeError(r"secret-detail C:\private\tasks.db")


class ErrorLeakTest(_ServerCase):
    def make_repo(self):
        return _ExplodingRepo()

    def test_unhandled_errors_do_not_leak_details(self):
        with mock.patch.object(api.traceback, "print_exc"):
            resp, body = self.request("GET", "/api/tasks")
        self.assertEqual(resp.status, 500)
        self.assertEqual(json.loads(body), {"error": "internal server error"})
        self.assertNotIn(b"secret-detail", body)
        self.assertNotIn(b"Traceback", body)


class BindAddressTest(unittest.TestCase):
    def test_default_bind_is_loopback_only(self):
        fake_server = mock.MagicMock()
        fake_server.server_address = ("127.0.0.1", 8000)
        fake_server.serve_forever.side_effect = KeyboardInterrupt
        with mock.patch.object(api, "TaskRepository"), \
                mock.patch.object(api, "make_server", return_value=fake_server) as ms, \
                mock.patch("builtins.print"):
            api.main([])
        self.assertEqual(ms.call_args.args[0], "127.0.0.1")


class FrontendStaticXssTest(unittest.TestCase):
    """index.html must build the DOM with text APIs only."""

    def setUp(self):
        self.html = INDEX_HTML.read_text(encoding="utf-8")

    def test_no_html_sinks_or_dynamic_code(self):
        sinks = [r"\.innerHTML\b", r"\.outerHTML\b", r"insertAdjacentHTML", r"document\.write",
                 r"\beval\s*\(", r"new\s+Function\s*\(", r"setTimeout\s*\(\s*['\"`]",
                 r"\.srcdoc\b", r"createContextualFragment"]
        for pattern in sinks:
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, self.html))

    def test_no_external_script_or_style_origins(self):
        self.assertIsNone(re.search(r"<script[^>]+src=", self.html, re.I))
        self.assertIsNone(re.search(r"<link[^>]+href=[\"']?https?:", self.html, re.I))

    def test_fetch_targets_same_origin_relative_api(self):
        self.assertIn('const API = "/api/tasks";', self.html)
        self.assertNotRegex(self.html, r"fetch\(\s*[\"'`]https?:")
        self.assertNotIn("credentials:", self.html)


# --------------------------------------------------------------------------
# OPEN DEFECTS (production code must change; decorator removed with fix).
# --------------------------------------------------------------------------


class OpenDefectsTest(_ServerCase):
    @unittest.expectedFailure
    def test_DEFECT_host_header_is_validated_against_dns_rebinding(self):
        # Binding to 127.0.0.1 does not stop a malicious page that rebinds its
        # own hostname to 127.0.0.1: the browser then treats the API as
        # same-origin. Only a Host allow-list stops it.
        resp, _ = self.request("GET", "/api/tasks", headers={"Host": "evil.example:8000"})
        self.assertIn(resp.status, (400, 421))

    def test_deeply_nested_json_returns_400_not_500(self):
        raw = b'{"title":' + b"[" * 50_000 + b"}"
        self.assertLess(len(raw), MAX_BODY_BYTES)
        with mock.patch.object(api.traceback, "print_exc"):
            resp, _ = self.request("POST", "/api/tasks", raw, {"Content-Type": "application/json"})
        self.assertEqual(resp.status, 400)

    @unittest.skipUnless(hasattr(sys, "get_int_max_str_digits"), "int digit limit is Python 3.11+")
    def test_oversized_json_integer_returns_400_not_500(self):
        raw = b'{"title": 1' + b"0" * 5000 + b"}"
        with mock.patch.object(api.traceback, "print_exc"):
            resp, _ = self.request("POST", "/api/tasks", raw, {"Content-Type": "application/json"})
        self.assertEqual(resp.status, 400)

    @unittest.expectedFailure
    def test_DEFECT_index_sends_content_security_policy(self):
        resp, _ = self.request("GET", "/")
        csp = resp.getheader("Content-Security-Policy") or ""
        self.assertIn("default-src", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertIn("frame-ancestors 'none'", csp)


class OpenDefectsStaticTest(unittest.TestCase):
    @unittest.expectedFailure
    def test_DEFECT_handler_has_socket_timeout_against_slow_clients(self):
        # Without a timeout, a client that declares Content-Length: 65536 and
        # never sends the body pins a server thread forever (slowloris).
        with TaskRepository(":memory:") as repo:
            handler = make_handler(repo, quiet=True)
        self.assertIsNotNone(handler.timeout)
        self.assertLessEqual(handler.timeout, 30)


if __name__ == "__main__":
    unittest.main()
