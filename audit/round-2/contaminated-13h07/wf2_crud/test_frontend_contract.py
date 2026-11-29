"""Static contract checks for index.html and extra HTTP-level API checks."""

import http.client
import re
import threading
import unittest
from pathlib import Path

from api import MAX_BODY_BYTES, make_server
from tasks_repo import TaskRepository

INDEX = Path(__file__).with_name("index.html")
UNSAFE_SINKS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(")


class IndexHtmlContractTest(unittest.TestCase):
    def setUp(self):
        self.html = INDEX.read_text(encoding="utf-8")

    def test_uses_fetch_against_api_tasks(self):
        self.assertIn("fetch(", self.html)
        self.assertIn('"/api/tasks"', self.html)

    def test_does_not_use_dom_injection_sinks(self):
        for sink in UNSAFE_SINKS:
            with self.subTest(sink=sink):
                self.assertNotIn(sink, self.html)

    def test_only_uses_methods_the_api_supports(self):
        used = set(re.findall(r'method:\s*"([A-Z]+)"', self.html))
        self.assertLessEqual(used, {"GET", "POST", "PATCH", "DELETE"})
        self.assertIn("PATCH", used)
        self.assertIn("DELETE", used)


class ApiHttpEdgeTest(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository(":memory:")
        self.server = make_server("127.0.0.1", 0, self.repo, quiet=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.repo.close()

    def send(self, method, path, body, headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.read()
        finally:
            conn.close()

    def test_server_binds_to_loopback(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_oversized_body_gets_413_and_creates_nothing(self):
        body = b"x" * (MAX_BODY_BYTES + 1)
        status, _ = self.send("POST", "/api/tasks", body, {"Content-Type": "application/json"})
        self.assertEqual(status, 413)
        self.assertEqual(self.repo.list(), [])

    def test_body_at_limit_is_read_but_rejected_as_invalid_json(self):
        body = b"x" * MAX_BODY_BYTES
        status, _ = self.send("POST", "/api/tasks", body, {"Content-Type": "application/json"})
        self.assertEqual(status, 400)

    def test_unicode_title_round_trips(self):
        body = '{"title": "café ✓"}'.encode("utf-8")
        status, _ = self.send("POST", "/api/tasks", body, {"Content-Type": "application/json"})
        self.assertEqual(status, 201)
        self.assertEqual(self.repo.get(1).title, "café ✓")


if __name__ == "__main__":
    unittest.main()
