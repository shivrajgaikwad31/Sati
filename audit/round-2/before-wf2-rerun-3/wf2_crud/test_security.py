"""Security regression tests for the task tracker. Run: python -m unittest -v

Tests decorated with @unittest.expectedFailure document KNOWN DEFECTS in
production code (see the AppSec review). When a defect is fixed, the test will
report "unexpected success" (which makes the run unsuccessful) - remove the
decorator at that point so the fix stays locked in.
"""
import http.client
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path

from api import TaskHandler, make_server
from tasks_repo import TaskRepository

INDEX_HTML = Path(__file__).with_name("index.html")
CSRF_TEXT_PLAIN_BODY = '{"title":"pwned=by-form"}'  # what <form enctype=text/plain> can emit


class SecurityApiTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = TaskRepository(Path(tmp.name) / "sec.db")
        self.server = make_server(self.repo, port=0)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, raw=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=raw, headers=dict(headers or {}))
            resp = conn.getresponse()
            payload = resp.read()
        finally:
            conn.close()
        return resp, payload

    def post_json(self, body, content_type="application/json"):
        return self.call("POST", "/api/tasks", raw=json.dumps(body),
                         headers={"Content-Type": content_type})


class InjectionTests(SecurityApiTestCase):
    def test_sql_metacharacters_in_title_are_stored_literally(self):
        evil = "x'); DROP TABLE tasks;-- \" OR 1=1"
        resp, _ = self.post_json({"title": evil})
        self.assertEqual(resp.status, 201)
        self.assertEqual([t["title"] for t in self.repo.list()], [evil])

    def test_reflected_field_name_is_served_as_json_with_nosniff(self):
        # json.dumps does not escape '<', so the protection is the JSON
        # content type plus nosniff (and textContent in the frontend).
        resp, payload = self.post_json({"title": "x", "<script>alert(1)</script>": 1})
        self.assertEqual(resp.status, 400)
        self.assertIn("application/json", resp.getheader("Content-Type"))
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(json.loads(payload)["error"]["code"], "unknown_field")

    def test_path_traversal_cannot_reach_source_files(self):
        for path in ("/../api.py", "/index.html/../api.py", "/%2e%2e/api.py",
                     "/api/tasks/../../tasks_repo.py", "/tasks.db", "/api.py"):
            with self.subTest(path=path):
                resp, payload = self.call("GET", path)
                self.assertEqual(resp.status, 404)
                self.assertNotIn(b"import", payload)


class RequestParsingTests(SecurityApiTestCase):
    def test_bad_content_length_values_rejected(self):
        for value, status in (("-1", 400), ("abc", 400), ("1e3", 400),
                              ("99999999999999999999", 413)):
            with self.subTest(content_length=value):
                resp, _ = self.call("POST", "/api/tasks", headers={
                    "Content-Type": "application/json", "Content-Length": value})
                self.assertEqual(resp.status, status)
        self.assertEqual(self.repo.list(), [])

    def test_ids_beyond_int64_do_not_reach_sqlite(self):
        resp, _ = self.call("GET", "/api/tasks/" + "9" * 19)
        self.assertEqual(resp.status, 404)


class CrossOriginTests(SecurityApiTestCase):
    def test_no_cors_headers_are_emitted(self):
        resp, _ = self.call("GET", "/api/tasks", headers={"Origin": "https://evil.example"})
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))

    def test_preflight_is_not_approved(self):
        resp, _ = self.call("OPTIONS", "/api/tasks/1", headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "DELETE"})
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
        self.assertIsNone(resp.getheader("Access-Control-Allow-Methods"))

    def test_json_with_charset_is_accepted(self):
        resp, _ = self.post_json({"title": "ok"}, "application/json; charset=utf-8")
        self.assertEqual(resp.status, 201)

    def test_localhost_host_headers_are_accepted(self):
        for host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            with self.subTest(host=host):
                resp, _ = self.call("GET", "/api/tasks", headers={"Host": host})
                self.assertEqual(resp.status, 200)

    @unittest.expectedFailure  # DEFECT SEC-1: CSRF via simple (text/plain) POST
    def test_non_json_content_type_is_rejected(self):
        resp, _ = self.call("POST", "/api/tasks", raw=CSRF_TEXT_PLAIN_BODY,
                            headers={"Content-Type": "text/plain"})
        self.assertEqual(resp.status, 415)
        self.assertEqual(self.repo.list(), [])

    @unittest.expectedFailure  # DEFECT SEC-2: no Host allow-list (DNS rebinding)
    def test_foreign_host_header_is_rejected(self):
        resp, _ = self.call("GET", "/api/tasks", headers={"Host": "attacker.example"})
        self.assertIn(resp.status, (400, 421))


class HardeningTests(SecurityApiTestCase):
    @unittest.expectedFailure  # DEFECT SEC-3: no socket timeout (slow-body DoS)
    def test_handler_has_socket_timeout(self):
        self.assertIsNotNone(TaskHandler.timeout)
        self.assertLessEqual(TaskHandler.timeout, 30)

    @unittest.expectedFailure  # DEFECT SEC-4: no anti-framing / CSP on index
    def test_index_forbids_framing(self):
        resp, _ = self.call("GET", "/")
        csp = resp.getheader("Content-Security-Policy") or ""
        xfo = (resp.getheader("X-Frame-Options") or "").upper()
        self.assertTrue("frame-ancestors 'none'" in csp or xfo == "DENY")


class FrontendStaticTests(unittest.TestCase):
    def setUp(self):
        self.source = INDEX_HTML.read_text(encoding="utf-8")

    def test_no_html_injection_sinks(self):
        sinks = r"\b(innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\s*\(|new\s+Function)"
        self.assertIsNone(re.search(sinks, self.source))

    def test_no_third_party_scripts(self):
        self.assertIsNone(re.search(r"<script[^>]+src\s*=", self.source, re.I))

    def test_fetch_uses_same_origin_relative_api(self):
        self.assertIn('const API = "/api/tasks";', self.source)
        self.assertNotRegex(self.source, r"fetch\(\s*['\"]https?://")


if __name__ == "__main__":
    unittest.main()
