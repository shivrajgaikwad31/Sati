"""Integration tests: real HTTP server on loopback + file-backed SQLite."""

import http.client
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from api import MAX_BODY_BYTES, make_server
from tasks_repo import TaskRepository

INDEX_HTML = Path(__file__).with_name("index.html")


class RunningServer:
    """Context manager: repo + server on an OS-assigned loopback port."""

    def __init__(self, db_path):
        self.repo = TaskRepository(db_path)
        self.server = make_server("127.0.0.1", 0, self.repo, quiet=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc_info):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.repo.close()

    def request(self, method, path, body=None, raw=None, content_type="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {}
        data = raw
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        if data is not None:
            headers["Content-Type"] = content_type
        try:
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            payload = resp.read()
        finally:
            conn.close()
        if payload and resp.getheader("Content-Type", "").startswith("application/json"):
            payload = json.loads(payload)
        return resp, payload


class PersistenceTest(unittest.TestCase):
    def test_tasks_survive_server_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "tasks.db")
            with RunningServer(db) as srv:
                _, first = srv.request("POST", "/api/tasks", {"title": "persist me"})
                srv.request("PATCH", f"/api/tasks/{first['id']}", {"done": True})
            with RunningServer(db) as srv:
                resp, data = srv.request("GET", "/api/tasks")
                self.assertEqual(resp.status, 200)
                self.assertEqual(data, [{"id": first["id"], "title": "persist me", "done": True}])

    def test_deleted_ids_are_not_reused(self):
        with RunningServer(":memory:") as srv:
            _, a = srv.request("POST", "/api/tasks", {"title": "a"})
            srv.request("DELETE", f"/api/tasks/{a['id']}")
            _, b = srv.request("POST", "/api/tasks", {"title": "b"})
            self.assertGreater(b["id"], a["id"])


class ServerBehaviourTest(unittest.TestCase):
    def setUp(self):
        self.srv = RunningServer(":memory:")
        self.srv.__enter__()
        self.addCleanup(self.srv.__exit__, None, None, None)

    def test_concurrent_creates_get_unique_ids(self):
        def create(i):
            resp, data = self.srv.request("POST", "/api/tasks", {"title": f"t{i}"})
            return resp.status, data["id"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(create, range(40)))
        self.assertTrue(all(status == 201 for status, _ in results))
        self.assertEqual(len({task_id for _, task_id in results}), 40)
        _, listed = self.srv.request("GET", "/api/tasks")
        self.assertEqual(len(listed), 40)

    def test_unicode_title_round_trips(self):
        title = "Café ☕ 日本語 🎉"
        _, created = self.srv.request("POST", "/api/tasks", {"title": title})
        _, fetched = self.srv.request("GET", f"/api/tasks/{created['id']}")
        self.assertEqual(fetched["title"], title)

    def test_markup_title_is_stored_verbatim(self):
        title = "<script>alert(1)</script>"
        _, created = self.srv.request("POST", "/api/tasks", {"title": title})
        _, listed = self.srv.request("GET", "/api/tasks")
        self.assertEqual(listed[0]["title"], title)
        self.assertEqual(created["title"], title)

    def test_lone_surrogate_title_is_client_error(self):
        resp, data = self.srv.request("POST", "/api/tasks", raw=b'{"title": "\\ud800"}')
        self.assertEqual(resp.status, 400, data)

    def test_oversized_content_length_is_413_json(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=10)
        try:
            conn.putrequest("POST", "/api/tasks")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(MAX_BODY_BYTES + 1))
            conn.endheaders()  # body deliberately never sent
            resp = conn.getresponse()
            data = json.loads(resp.read())
        finally:
            conn.close()
        self.assertEqual(resp.status, 413)
        self.assertIn("error", data)

    def test_body_at_size_limit_is_not_413(self):
        padding = " " * (MAX_BODY_BYTES - len(b'{"title":"x"}'))
        resp, _ = self.srv.request("POST", "/api/tasks", raw=b'{"title":"x"}' + padding.encode())
        self.assertEqual(resp.status, 201)

    def test_deeply_nested_json_is_client_error_not_500(self):
        # DEFECT PROBE: json.loads raises RecursionError, which api.py does not
        # catch in parse_json_body, so this is expected to return 500 today.
        raw = b"[" * 20000 + b"]" * 20000
        resp, data = self.srv.request("POST", "/api/tasks", raw=raw)
        self.assertEqual(resp.status, 400, data)

    def test_server_still_healthy_after_bad_requests(self):
        self.srv.request("POST", "/api/tasks", raw=b"{bad")
        self.srv.request("GET", "/api/tasks/abc")
        resp, data = self.srv.request("GET", "/api/tasks")
        self.assertEqual((resp.status, data), (200, []))


class FrontendContractTest(unittest.TestCase):
    """Static checks that index.html matches the API and avoids DOM XSS sinks."""

    @classmethod
    def setUpClass(cls):
        cls.html = INDEX_HTML.read_text(encoding="utf-8")

    def test_uses_fetch_against_tasks_api(self):
        self.assertIn("fetch(", self.html)
        self.assertIn('"/api/tasks"', self.html)

    def test_uses_patch_for_updates(self):
        self.assertIn('method: "PATCH"', self.html)
        self.assertNotIn('method: "PUT"', self.html)

    def test_no_html_injection_sinks(self):
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            with self.subTest(sink=sink):
                self.assertNotIn(sink, self.html)

    def test_served_page_equals_file_on_disk(self):
        with RunningServer(":memory:") as srv:
            resp, body = srv.request("GET", "/")
        self.assertEqual(resp.status, 200)
        self.assertEqual(body, INDEX_HTML.read_bytes())


if __name__ == "__main__":
    unittest.main()
