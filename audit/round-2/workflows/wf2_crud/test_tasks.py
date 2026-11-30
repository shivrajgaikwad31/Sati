import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from api import make_server
from tasks_repo import TaskRepository


class RepoTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = TaskRepository(Path(self._tmp.name) / "t.db")

    def test_create_and_get(self):
        t = self.repo.create("  write  ")
        self.assertEqual(t, {"id": t["id"], "title": "write", "done": False})
        self.assertEqual(self.repo.get(t["id"]), t)

    def test_get_missing_and_huge_id(self):
        self.assertIsNone(self.repo.get(999))
        self.assertIsNone(self.repo.get(2**63))

    def test_list_ordered(self):
        a = self.repo.create("a")
        b = self.repo.create("b")
        self.assertEqual(self.repo.list(), [a, b])

    def test_update_partial(self):
        t = self.repo.create("a")
        out = self.repo.update(t["id"], done=True)
        self.assertEqual(out["title"], "a")
        self.assertTrue(self.repo.get(t["id"])["done"])
        self.assertEqual(self.repo.update(t["id"], title="b")["title"], "b")
        self.assertTrue(self.repo.get(t["id"])["done"])

    def test_update_missing(self):
        self.assertIsNone(self.repo.update(5, title="x"))

    def test_delete(self):
        t = self.repo.create("a")
        self.assertTrue(self.repo.delete(t["id"]))
        self.assertFalse(self.repo.delete(t["id"]))
        self.assertIsNone(self.repo.get(t["id"]))

    def test_validation(self):
        for bad in ("", "   ", None, 5, "x" * 201):
            with self.assertRaises(ValueError):
                self.repo.create(bad)
        with self.assertRaises(ValueError):
            self.repo.create("a", done=1)
        t = self.repo.create("a")
        with self.assertRaises(ValueError):
            self.repo.update(t["id"], done="yes")

    def test_memory_rejected(self):
        with self.assertRaises(ValueError):
            TaskRepository(":memory:")

    def test_persists_across_instances(self):
        self.repo.create("a")
        again = TaskRepository(self.repo.db_path)
        self.assertEqual(len(again.list()), 1)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        repo = TaskRepository(Path(self._tmp.name) / "t.db")
        self.server = make_server(repo, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def _stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def call(self, method, path, body=None, raw=None):
        data = raw if raw is not None else (
            None if body is None else json.dumps(body).encode())
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                text = r.read()
                return r.status, (json.loads(text) if text else None)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_crud_flow(self):
        status, task = self.call("POST", "/api/tasks", {"title": "a"})
        self.assertEqual((status, task["done"]), (201, False))
        tid = task["id"]
        self.assertEqual(self.call("GET", "/api/tasks"), (200, [task]))
        self.assertEqual(self.call("GET", f"/api/tasks/{tid}"), (200, task))
        status, out = self.call("PUT", f"/api/tasks/{tid}", {"title": "b", "done": True})
        self.assertEqual((status, out["title"], out["done"]), (200, "b", True))
        status, out = self.call("PATCH", f"/api/tasks/{tid}", {"done": False})
        self.assertEqual((out["title"], out["done"]), ("b", False))
        self.assertEqual(self.call("DELETE", f"/api/tasks/{tid}"), (204, None))
        self.assertEqual(self.call("GET", f"/api/tasks/{tid}")[0], 404)

    def test_bad_input_400(self):
        self.assertEqual(self.call("POST", "/api/tasks", {})[0], 400)
        self.assertEqual(self.call("POST", "/api/tasks", {"title": ""})[0], 400)
        self.assertEqual(self.call("POST", "/api/tasks", {"title": "a", "done": 1})[0], 400)
        self.assertEqual(self.call("POST", "/api/tasks", raw=b"{bad")[0], 400)
        self.assertEqual(self.call("POST", "/api/tasks", raw=b"[1]")[0], 400)
        self.assertEqual(self.call("POST", "/api/tasks")[0], 400)

    def test_put_requires_both_fields(self):
        _, t = self.call("POST", "/api/tasks", {"title": "a"})
        self.assertEqual(self.call("PUT", f"/api/tasks/{t['id']}", {"title": "b"})[0], 400)
        self.assertEqual(
            self.call("PUT", f"/api/tasks/{t['id']}", {"title": None, "done": True})[0], 400)

    def test_404_and_405(self):
        self.assertEqual(self.call("GET", "/nope")[0], 404)
        self.assertEqual(self.call("GET", "/api/tasks/abc")[0], 404)
        self.assertEqual(self.call("GET", f"/api/tasks/{2**63}")[0], 404)
        self.assertEqual(self.call("PUT", "/api/tasks/99", {"title": "a", "done": True})[0], 404)
        self.assertEqual(self.call("DELETE", "/api/tasks/99")[0], 404)
        self.assertEqual(self.call("DELETE", "/api/tasks")[0], 405)
        self.assertEqual(self.call("POST", "/api/tasks/1", {"title": "a"})[0], 405)

    def test_patch_invalid_and_zero_id(self):
        _, t = self.call("POST", "/api/tasks", {"title": "a"})
        self.assertEqual(self.call("PATCH", f"/api/tasks/{t['id']}", {"done": "yes"})[0], 400)
        self.assertEqual(self.call("PATCH", f"/api/tasks/{t['id']}", {"title": ""})[0], 400)
        self.assertEqual(self.call("GET", "/api/tasks/0")[0], 404)
        self.assertEqual(self.call("GET", f"/api/tasks/{t['id']}"), (200, t))

    def test_serves_index(self):
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn("text/html", r.headers["Content-Type"])
            self.assertIn(b"/api/tasks", r.read())


if __name__ == "__main__":
    unittest.main()
