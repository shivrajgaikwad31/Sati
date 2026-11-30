"""Security tests for the task tracker API and frontend (unittest, stdlib only).

Tests marked expectedFailure document open security defects in api.py
(production code is not changed by the security review).
"""
import http.client
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path

from api import INDEX_PATH, make_server
from tasks_repo import TaskRepository


class SecurityServerCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)  # LIFO: runs after the server is stopped
        server = make_server(TaskRepository(Path(tmp.name) / "t.db"), port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join()

        self.addCleanup(stop)
        self.port = server.server_address[1]

    def request(self, method, path, raw=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=raw, headers=headers or {})
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
        finally:
            conn.close()

    def post_json(self, body, content_type="application/json"):
        return self.request(
            "POST", "/api/tasks", json.dumps(body).encode(),
            {"Content-Type": content_type},
        )

    def assert_alive(self):
        status, _, _ = self.request("GET", "/api/tasks")
        self.assertEqual(status, 200)


class InjectionTests(SecurityServerCase):
    def test_sql_injection_title_stored_literally(self):
        title = "a'); DROP TABLE tasks; --"
        status, _, data = self.post_json({"title": title})
        self.assertEqual(status, 201)
        self.assertEqual(json.loads(data)["title"], title)
        status, _, data = self.request("GET", "/api/tasks")
        self.assertEqual((status, len(json.loads(data))), (200, 1))

    def test_sql_injection_in_path_is_404(self):
        for path in ("/api/tasks/1%20OR%201=1", "/api/tasks/1;DROP", "/api/tasks/-1"):
            status, _, _ = self.request("GET", path)
            self.assertEqual(status, 404, path)
        self.assert_alive()

    def test_html_title_returned_as_json_not_html(self):
        payload = "<script>alert(1)</script><img src=x onerror=alert(1)>"
        status, headers, data = self.post_json({"title": payload})
        self.assertEqual(status, 201)
        self.assertIn("application/json", headers["content-type"])
        self.assertEqual(json.loads(data)["title"], payload)

    def test_type_confusion_on_done_rejected(self):
        for bad in ("true", 1, [], {}):
            status, _, _ = self.post_json({"title": "a", "done": bad})
            self.assertEqual(status, 400, repr(bad))


class PathTraversalTests(SecurityServerCase):
    def test_traversal_does_not_serve_source(self):
        for path in ("/../api.py", "/index.html/../api.py", "/api.py",
                     "/api/tasks/../../tasks.db", "/%2e%2e/api.py"):
            status, _, data = self.request("GET", path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"import", data, path)


class RobustnessTests(SecurityServerCase):
    def test_negative_content_length_rejected(self):
        status, _, _ = self.request(
            "POST", "/api/tasks", None,
            {"Content-Type": "application/json", "Content-Length": "-5"})
        self.assertEqual(status, 400)
        self.assert_alive()

    def test_oversized_content_length_rejected_without_body(self):
        status, _, _ = self.request(
            "POST", "/api/tasks", None,
            {"Content-Type": "application/json", "Content-Length": "100000000"})
        self.assertEqual(status, 413)
        self.assert_alive()

    def test_deeply_nested_json_does_not_crash_or_leak(self):
        raw = b"[" * 50000  # below MAX_BODY, deep enough for RecursionError
        status, _, data = self.request(
            "POST", "/api/tasks", raw, {"Content-Type": "application/json"})
        self.assertIn(status, (400, 500))
        body = json.loads(data)
        self.assertEqual(set(body), {"error"})
        self.assertNotIn("Traceback", body["error"])
        self.assert_alive()

    def test_lone_surrogate_title_does_not_crash_server(self):
        raw = b'{"title": "\\ud800"}'
        status, _, data = self.request(
            "POST", "/api/tasks", raw, {"Content-Type": "application/json"})
        self.assertIn(status, (400, 500))
        self.assertIn("error", json.loads(data))
        self.assert_alive()


class CorsTests(SecurityServerCase):
    def test_no_cors_headers_for_foreign_origin(self):
        _, headers, _ = self.request(
            "GET", "/api/tasks", headers={"Origin": "https://evil.example"})
        self.assertNotIn("access-control-allow-origin", headers)

    def test_preflight_not_granted(self):
        status, headers, _ = self.request("OPTIONS", "/api/tasks/1", headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "DELETE",
        })
        self.assertNotIn("access-control-allow-origin", headers)
        self.assertNotIn("access-control-allow-methods", headers)
        self.assertGreaterEqual(status, 400)


class OpenDefectTests(SecurityServerCase):
    """Documented defects. Remove expectedFailure once api.py is fixed."""

    @unittest.expectedFailure
    def test_csrf_text_plain_post_rejected(self):
        # A cross-site <form enctype="text/plain"> or no-cors fetch can send
        # this without a CORS preflight; the server parses it as JSON anyway.
        status, _, _ = self.post_json({"title": "csrf"}, content_type="text/plain")
        self.assertEqual(status, 415)

    @unittest.expectedFailure
    def test_foreign_origin_write_rejected(self):
        status, _, _ = self.request(
            "POST", "/api/tasks", b'{"title": "x"}',
            {"Content-Type": "application/json", "Origin": "https://evil.example"})
        self.assertEqual(status, 403)

    @unittest.expectedFailure
    def test_dns_rebinding_foreign_host_rejected(self):
        status, _, _ = self.request(
            "GET", "/api/tasks", headers={"Host": "evil.example:8000"})
        self.assertIn(status, (400, 403, 421))

    @unittest.expectedFailure
    def test_nosniff_header_present(self):
        _, headers, _ = self.request("GET", "/api/tasks")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")

    @unittest.expectedFailure
    def test_index_has_anti_framing_protection(self):
        _, headers, _ = self.request("GET", "/")
        xfo = headers.get("x-frame-options", "").upper()
        csp = headers.get("content-security-policy", "")
        self.assertTrue(xfo in ("DENY", "SAMEORIGIN") or "frame-ancestors" in csp)


class FrontendStaticTests(unittest.TestCase):
    def setUp(self):
        self.html = INDEX_PATH.read_text(encoding="utf-8")

    def test_no_dangerous_dom_sinks(self):
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML",
                     "document.write", "eval(", "new Function"):
            self.assertNotIn(sink, self.html, sink)

    def test_task_title_rendered_with_text_content(self):
        self.assertRegex(self.html, r"\.textContent\s*=\s*task\.title")

    def test_no_external_scripts(self):
        self.assertIsNone(re.search(r"<script[^>]+src=", self.html, re.I))

    def test_fetch_uses_relative_api_path(self):
        self.assertIn('const API = "/api/tasks"', self.html)


if __name__ == "__main__":
    unittest.main()
