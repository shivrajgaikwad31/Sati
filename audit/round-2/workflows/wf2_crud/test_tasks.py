import http.client
import json
import os
import tempfile
import threading
import unittest

from api import create_server
from tasks_repo import MAX_TITLE_LENGTH, TaskRepository


class TaskRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository(":memory:")
        self.addCleanup(self.repo.close)

    def test_create_returns_task_with_defaults(self):
        task = self.repo.create("  write tests  ")
        self.assertEqual(task, {"id": 1, "title": "write tests", "done": False})

    def test_create_rejects_invalid_input(self):
        for bad in ("", "   ", None, 5, "x" * (MAX_TITLE_LENGTH + 1)):
            with self.subTest(title=bad), self.assertRaises(ValueError):
                self.repo.create(bad)
        for bad in (1, 0, "true", None):
            with self.subTest(done=bad), self.assertRaises(ValueError):
                self.repo.create("ok", done=bad)

    def test_get_returns_none_when_missing(self):
        self.assertIsNone(self.repo.get(99))

    def test_get_returns_created_task(self):
        created = self.repo.create("a", done=True)
        self.assertEqual(self.repo.get(created["id"]), created)

    def test_list_is_ordered_by_id(self):
        self.repo.create("a")
        self.repo.create("b")
        self.assertEqual([t["title"] for t in self.repo.list()], ["a", "b"])

    def test_update_changes_only_supplied_fields(self):
        task = self.repo.create("a")
        after_done = self.repo.update(task["id"], done=True)
        self.assertEqual(after_done, {"id": task["id"], "title": "a", "done": True})
        after_title = self.repo.update(task["id"], title="b")
        self.assertEqual(after_title, {"id": task["id"], "title": "b", "done": True})
        self.assertEqual(self.repo.get(task["id"]), after_title)

    def test_update_missing_returns_none(self):
        self.assertIsNone(self.repo.update(5, title="x"))

    def test_update_rejects_invalid_values(self):
        task = self.repo.create("a")
        with self.assertRaises(ValueError):
            self.repo.update(task["id"], title="")
        with self.assertRaises(ValueError):
            self.repo.update(task["id"], done="yes")
        self.assertEqual(self.repo.get(task["id"])["title"], "a")

    def test_delete_reports_whether_row_existed(self):
        task = self.repo.create("a")
        self.assertTrue(self.repo.delete(task["id"]))
        self.assertFalse(self.repo.delete(task["id"]))
        self.assertIsNone(self.repo.get(task["id"]))

    def test_ids_are_not_reused_after_delete(self):
        first = self.repo.create("a")
        self.repo.delete(first["id"])
        self.assertGreater(self.repo.create("b")["id"], first["id"])

    def test_title_at_max_length_is_accepted(self):
        title = "x" * MAX_TITLE_LENGTH
        self.assertEqual(self.repo.create(title)["title"], title)

    def test_update_without_fields_returns_unchanged_task(self):
        task = self.repo.create("a", done=True)
        self.assertEqual(self.repo.update(task["id"]), task)

    def test_concurrent_creates_get_unique_ids(self):
        ids = []

        def worker():
            for _ in range(10):
                ids.append(self.repo.create("t")["id"])

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(len(set(ids)), 80)
        self.assertEqual(len(self.repo.list()), 80)

    def test_data_persists_in_file_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "t.db")
            repo = TaskRepository(path)
            repo.create("persisted")
            repo.close()
            reopened = TaskRepository(path)
            try:
                self.assertEqual(reopened.list()[0]["title"], "persisted")
            finally:
                reopened.close()


class ApiTests(unittest.TestCase):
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

    def call(self, method, path, body=None, raw=None, content_type="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            payload = raw if raw is not None else (
                json.dumps(body).encode() if body is not None else None
            )
            headers = {"Content-Type": content_type} if payload is not None else {}
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            parsed = json.loads(data) if data and "json" in (resp.getheader("Content-Type") or "") else data
            return resp.status, resp, parsed
        finally:
            conn.close()

    def make(self, title="t", **extra):
        status, _, task = self.call("POST", "/api/tasks", {"title": title, **extra})
        self.assertEqual(status, 201)
        return task

    # ---- list / create ----
    def test_list_starts_empty(self):
        status, _, data = self.call("GET", "/api/tasks")
        self.assertEqual((status, data), (200, []))

    def test_create_returns_201_with_location(self):
        status, resp, task = self.call("POST", "/api/tasks", {"title": " buy milk "})
        self.assertEqual(status, 201)
        self.assertEqual(task, {"id": 1, "title": "buy milk", "done": False})
        self.assertEqual(resp.getheader("Location"), "/api/tasks/1")

    def test_create_rejects_bad_bodies(self):
        cases = [
            {},
            {"title": ""},
            {"title": 5},
            {"title": "x" * (MAX_TITLE_LENGTH + 1)},
            {"title": "ok", "done": "true"},
            {"title": "ok", "done": 1},
            {"title": "ok", "extra": 1},
            ["not", "an", "object"],
        ]
        for body in cases:
            with self.subTest(body=body):
                status, _, data = self.call("POST", "/api/tasks", body)
                self.assertEqual(status, 400)
                self.assertIn("error", data)
        self.assertEqual(self.repo.list(), [])

    def test_create_rejects_invalid_json(self):
        status, _, data = self.call("POST", "/api/tasks", raw=b"{nope")
        self.assertEqual(status, 400)
        self.assertIn("error", data)

    def test_create_rejects_wrong_content_type(self):
        status, _, _ = self.call(
            "POST", "/api/tasks", raw=b'{"title":"x"}', content_type="text/plain"
        )
        self.assertEqual(status, 415)

    def test_oversized_content_length_is_rejected(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("POST", "/api/tasks")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(10 * 1024 * 1024))
            conn.endheaders()
            self.assertEqual(conn.getresponse().status, 413)
        finally:
            conn.close()

    def test_titles_with_markup_are_stored_verbatim(self):
        title = "<script>alert(1)</script>"
        self.assertEqual(self.make(title)["title"], title)

    # ---- get ----
    def test_get_existing_and_missing(self):
        task = self.make("a")
        self.assertEqual(self.call("GET", f"/api/tasks/{task['id']}")[2], task)
        self.assertEqual(self.call("GET", "/api/tasks/999")[0], 404)

    def test_non_numeric_or_negative_id_is_404(self):
        for path in ("/api/tasks/abc", "/api/tasks/-1", "/api/tasks/1/x", "/nope"):
            with self.subTest(path=path):
                self.assertEqual(self.call("GET", path)[0], 404)

    # ---- update ----
    def test_put_replaces_whole_task(self):
        task = self.make("a")
        status, _, data = self.call(
            "PUT", f"/api/tasks/{task['id']}", {"title": "b", "done": True}
        )
        self.assertEqual(status, 200)
        self.assertEqual(data, {"id": task["id"], "title": "b", "done": True})

    def test_put_requires_both_fields(self):
        task = self.make("a")
        for body in ({"title": "b"}, {"done": True}):
            with self.subTest(body=body):
                self.assertEqual(self.call("PUT", f"/api/tasks/{task['id']}", body)[0], 400)

    def test_patch_is_partial(self):
        task = self.make("a")
        _, _, data = self.call("PATCH", f"/api/tasks/{task['id']}", {"done": True})
        self.assertEqual(data, {"id": task["id"], "title": "a", "done": True})
        _, _, data = self.call("PATCH", f"/api/tasks/{task['id']}", {"title": "z"})
        self.assertEqual(data, {"id": task["id"], "title": "z", "done": True})

    def test_patch_rejects_empty_and_invalid_bodies(self):
        task = self.make("a")
        for body in ({}, {"done": "false"}, {"title": " "}):
            with self.subTest(body=body):
                self.assertEqual(self.call("PATCH", f"/api/tasks/{task['id']}", body)[0], 400)
        self.assertEqual(self.repo.get(task["id"]), task)

    def test_update_missing_task_is_404(self):
        self.assertEqual(self.call("PATCH", "/api/tasks/42", {"done": True})[0], 404)
        self.assertEqual(
            self.call("PUT", "/api/tasks/42", {"title": "x", "done": False})[0], 404
        )

    # ---- delete ----
    def test_delete_returns_204_then_404(self):
        task = self.make("a")
        status, _, data = self.call("DELETE", f"/api/tasks/{task['id']}")
        self.assertEqual((status, data), (204, b""))
        self.assertEqual(self.call("DELETE", f"/api/tasks/{task['id']}")[0], 404)
        self.assertEqual(self.call("GET", "/api/tasks")[2], [])

    # ---- misc ----
    def test_unsupported_method_gets_405_with_allow(self):
        status, resp, _ = self.call("PUT", "/api/tasks", {"title": "x", "done": False})
        self.assertEqual(status, 405)
        self.assertIn("POST", resp.getheader("Allow"))

    def test_root_serves_frontend(self):
        status, resp, data = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", resp.getheader("Content-Type"))
        self.assertIn(b"/api/tasks", data)
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        self.assertIn("default-src", resp.getheader("Content-Security-Policy"))

    def _raw_post(self, headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("POST", "/api/tasks")
            for key, value in headers.items():
                conn.putheader(key, value)
            conn.endheaders()
            return conn.getresponse().status
        finally:
            conn.close()

    def test_missing_content_length_is_411(self):
        self.assertEqual(self._raw_post({"Content-Type": "application/json"}), 411)

    def test_invalid_content_length_is_400(self):
        for value in ("abc", "-5"):
            with self.subTest(value=value):
                headers = {"Content-Type": "application/json", "Content-Length": value}
                self.assertEqual(self._raw_post(headers), 400)

    def test_non_utf8_body_is_400(self):
        status, _, data = self.call("POST", "/api/tasks", raw=b"\xff\xfe")
        self.assertEqual(status, 400)
        self.assertIn("error", data)

    def test_put_rejects_non_boolean_done(self):
        task = self.make("a")
        status, _, _ = self.call(
            "PUT", f"/api/tasks/{task['id']}", {"title": "b", "done": 1}
        )
        self.assertEqual(status, 400)
        self.assertEqual(self.repo.get(task["id"]), task)

    def test_unicode_title_round_trips(self):
        title = "café ✓ 日本語"
        task = self.make(title)
        self.assertEqual(self.call("GET", f"/api/tasks/{task['id']}")[2]["title"], title)

    def test_error_responses_are_json(self):
        status, resp, data = self.call("GET", "/api/tasks/999")
        self.assertEqual(status, 404)
        self.assertIn("application/json", resp.getheader("Content-Type"))
        self.assertIn("error", data)

    def test_delete_on_collection_is_405(self):
        self.assertEqual(self.call("DELETE", "/api/tasks")[0], 405)

    def test_index_html_path_serves_frontend(self):
        self.assertEqual(self.call("GET", "/index.html")[0], 200)

    def test_query_string_is_ignored_in_routing(self):
        self.assertEqual(self.call("GET", "/api/tasks?x=1")[0], 200)


if __name__ == "__main__":
    unittest.main()
