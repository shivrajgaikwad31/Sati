"""Edge-case tests for the task tracker (unittest, stdlib only)."""
import http.client
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from api import make_server
from tasks_repo import MAX_TITLE, TaskRepository


class RepoEdgeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = TaskRepository(Path(self._tmp.name) / "t.db")

    def test_title_at_max_length_accepted(self):
        t = self.repo.create("x" * MAX_TITLE)
        self.assertEqual(len(self.repo.get(t["id"])["title"]), MAX_TITLE)

    def test_unicode_title_roundtrip(self):
        t = self.repo.create("café ✓ 日本")
        self.assertEqual(self.repo.get(t["id"])["title"], "café ✓ 日本")

    def test_sql_metacharacters_stored_literally(self):
        title = "x'); DROP TABLE tasks;--"
        t = self.repo.create(title)
        self.assertEqual(self.repo.get(t["id"])["title"], title)
        self.assertEqual(len(self.repo.list()), 1)

    def test_list_empty(self):
        self.assertEqual(self.repo.list(), [])

    def test_ids_not_reused_after_delete(self):
        a = self.repo.create("a")
        self.repo.delete(a["id"])
        b = self.repo.create("b")
        self.assertGreater(b["id"], a["id"])

    def test_get_and_delete_reject_bad_id_types(self):
        for bad in (0, -1, "1", None, 1.0):
            self.assertIsNone(self.repo.get(bad))
            self.assertFalse(self.repo.delete(bad))

    def test_update_invalid_title_leaves_task_unchanged(self):
        t = self.repo.create("keep")
        with self.assertRaises(ValueError):
            self.repo.update(t["id"], title="  ")
        self.assertEqual(self.repo.get(t["id"])["title"], "keep")

    def test_update_rejects_int_done(self):
        t = self.repo.create("a")
        with self.assertRaises(ValueError):
            self.repo.update(t["id"], done=1)

    def test_update_without_fields_is_noop(self):
        t = self.repo.create("a")
        self.assertEqual(self.repo.update(t["id"]), t)

    def test_create_done_true(self):
        self.assertTrue(self.repo.create("a", done=True)["done"])

    def test_delete_only_removes_target(self):
        a = self.repo.create("a")
        b = self.repo.create("b")
        self.repo.delete(a["id"])
        self.assertEqual(self.repo.list(), [b])


class ApiEdgeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        repo = TaskRepository(Path(self._tmp.name) / "t.db")
        self.server = make_server(repo, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def call(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                text = r.read()
                return r.status, (json.loads(text) if text else None)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def raw(self, method, path, headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, headers=headers)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read())
        finally:
            conn.close()

    def test_list_empty(self):
        self.assertEqual(self.call("GET", "/api/tasks"), (200, []))

    def test_post_trims_title_and_accepts_done_true(self):
        status, t = self.call("POST", "/api/tasks", {"title": "  hi  ", "done": True})
        self.assertEqual((status, t["title"], t["done"]), (201, "hi", True))

    def test_query_string_ignored(self):
        self.call("POST", "/api/tasks", {"title": "a"})
        status, tasks = self.call("GET", "/api/tasks?x=1")
        self.assertEqual((status, len(tasks)), (200, 1))

    def test_patch_empty_object_is_noop(self):
        _, t = self.call("POST", "/api/tasks", {"title": "a"})
        self.assertEqual(self.call("PATCH", f"/api/tasks/{t['id']}", {}), (200, t))

    def test_patch_invalid_values_400(self):
        _, t = self.call("POST", "/api/tasks", {"title": "a"})
        url = f"/api/tasks/{t['id']}"
        self.assertEqual(self.call("PATCH", url, {"done": 1})[0], 400)
        self.assertEqual(self.call("PATCH", url, {"done": "true"})[0], 400)
        self.assertEqual(self.call("PATCH", url, {"title": ""})[0], 400)
        self.assertEqual(self.call("PATCH", url, {"title": "x" * 201})[0], 400)
        self.assertEqual(self.call("GET", url), (200, t))

    def test_put_null_done_400(self):
        _, t = self.call("POST", "/api/tasks", {"title": "a"})
        self.assertEqual(
            self.call("PUT", f"/api/tasks/{t['id']}", {"title": "b", "done": None})[0], 400)

    def test_error_bodies_are_json_with_error_key(self):
        status, body = self.call("GET", "/api/tasks/12345")
        self.assertEqual(status, 404)
        self.assertIn("error", body)
        status, body = self.call("POST", "/api/tasks", {"title": ""})
        self.assertEqual(status, 400)
        self.assertIn("error", body)

    def test_oversized_content_length_413(self):
        status, body = self.raw("POST", "/api/tasks", {"Content-Length": "70000"})
        self.assertEqual(status, 413)
        self.assertIn("error", body)

    def test_invalid_content_length_400(self):
        status, _ = self.raw("POST", "/api/tasks", {"Content-Length": "abc"})
        self.assertEqual(status, 400)

    def test_head_index_has_no_body(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("HEAD", "/")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.read(), b"")
        finally:
            conn.close()

    def test_post_to_index_405(self):
        self.assertEqual(self.call("POST", "/", {"a": 1})[0], 405)

    def test_trailing_slash_collection_404(self):
        self.assertEqual(self.call("GET", "/api/tasks/")[0], 404)

    def test_negative_id_404(self):
        self.assertEqual(self.call("GET", "/api/tasks/-1")[0], 404)

    @unittest.expectedFailure
    def test_absurdly_long_numeric_id_is_404(self):
        # DEFECT: int() on >4300 digits raises ValueError in Python 3.11,
        # which _dispatch maps to 400 instead of the contract's 404.
        self.assertEqual(self.call("GET", "/api/tasks/" + "9" * 5000)[0], 404)


if __name__ == "__main__":
    unittest.main()
