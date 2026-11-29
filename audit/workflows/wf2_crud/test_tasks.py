import http.client
import json
import threading
import unittest

from api import make_server
from tasks_repo import TaskRepository


class RepoTests(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository()

    def tearDown(self):
        self.repo.close()

    def test_crud(self):
        t = self.repo.create("  a  ")
        self.assertEqual(t, {"id": t["id"], "title": "a", "done": False})
        self.assertEqual(self.repo.get(t["id"]), t)
        self.assertEqual(self.repo.list(), [t])
        u = self.repo.update(t["id"], done=True)
        self.assertEqual(u["title"], "a")
        self.assertTrue(u["done"])
        self.assertEqual(self.repo.update(t["id"], title="b")["done"], True)
        self.assertTrue(self.repo.delete(t["id"]))
        self.assertFalse(self.repo.delete(t["id"]))
        self.assertIsNone(self.repo.get(t["id"]))
        self.assertIsNone(self.repo.update(t["id"], done=True))

    def test_validation(self):
        for bad in ("", "   ", "x" * 201, None, 5):
            with self.assertRaises(ValueError):
                self.repo.create(bad)
        with self.assertRaises(ValueError):
            self.repo.create("ok", done=1)
        t = self.repo.create("x" * 200)
        with self.assertRaises(ValueError):
            self.repo.update(t["id"], done="yes")
        with self.assertRaises(ValueError):
            self.repo.update(t["id"], title="")


class RepoFileTests(unittest.TestCase):
    def test_persists_on_disk(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.db")
            r = TaskRepository(path)
            t = r.create("keep", done=True)
            r.close()
            r = TaskRepository(path)
            try:
                self.assertEqual(r.list(), [t])
            finally:
                r.close()


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository()
        self.server = make_server(self.repo, port=0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.repo.close()

    def req(self, method, path, body=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        data = raw if raw is not None else (None if body is None else json.dumps(body))
        c.request(method, path, body=data, headers={"Content-Type": "application/json"})
        r = c.getresponse()
        payload = r.read()
        c.close()
        return r.status, (json.loads(payload) if payload and r.getheader(
            "Content-Type", "").startswith("application/json") else payload)

    def test_full_flow(self):
        self.assertEqual(self.req("GET", "/api/tasks"), (200, []))
        s, t = self.req("POST", "/api/tasks", {"title": "write"})
        self.assertEqual(s, 201)
        self.assertEqual(t["done"], False)
        url = "/api/tasks/%d" % t["id"]
        self.assertEqual(self.req("GET", url), (200, t))
        s, u = self.req("PATCH", url, {"done": True})
        self.assertEqual((s, u["done"], u["title"]), (200, True, "write"))
        s, u = self.req("PUT", url, {"title": "new"})
        self.assertEqual((s, u["title"]), (200, "new"))
        self.assertEqual(self.req("GET", "/api/tasks")[1], [u])
        self.assertEqual(self.req("DELETE", url)[0], 204)
        self.assertEqual(self.req("GET", url)[0], 404)
        self.assertEqual(self.req("DELETE", url)[0], 404)

    def test_errors(self):
        self.assertEqual(self.req("POST", "/api/tasks", {})[0], 400)
        self.assertEqual(self.req("POST", "/api/tasks", {"title": ""})[0], 400)
        self.assertEqual(self.req("POST", "/api/tasks", {"title": "a", "done": "no"})[0], 400)
        self.assertEqual(self.req("POST", "/api/tasks", raw="{bad")[0], 400)
        self.assertEqual(self.req("POST", "/api/tasks", raw="[1]")[0], 400)
        self.assertEqual(self.req("PATCH", "/api/tasks/1", {"done": True})[0], 404)
        _, t = self.req("POST", "/api/tasks", {"title": "a"})
        url = "/api/tasks/%d" % t["id"]
        self.assertEqual(self.req("PATCH", url, {})[0], 400)
        self.assertEqual(self.req("PATCH", url, {"id": 9})[0], 400)
        self.assertEqual(self.req("PATCH", url, {"done": 1})[0], 400)
        s, body = self.req("GET", "/api/nope")
        self.assertEqual((s, "error" in body), (404, True))
        self.assertEqual(self.req("GET", "/api/tasks/abc")[0], 404)

    def test_more_validation_and_limits(self):
        self.assertEqual(self.req("POST", "/api/tasks", {"title": "   "})[0], 400)
        self.assertEqual(self.req("POST", "/api/tasks", {"title": "x" * 201})[0], 400)
        self.assertEqual(self.req("POST", "/api/tasks", {"title": 5})[0], 400)
        self.assertEqual(self.req("POST", "/api/tasks", {"title": "x" * 70000})[0], 400)
        s, t = self.req("POST", "/api/tasks", {"title": "x" * 200, "done": True})
        self.assertEqual((s, t["done"]), (201, True))
        s, t = self.req("POST", "/api/tasks", {"title": "café ✓"})
        self.assertEqual((s, t["title"]), (201, "café ✓"))
        self.assertEqual(self.req("GET", "/api/tasks/%d" % t["id"])[1], t)

    def test_unknown_routes_and_trailing_slash(self):
        self.assertEqual(self.req("DELETE", "/api/tasks")[0], 404)
        self.assertEqual(self.req("POST", "/api/tasks/1", {"title": "a"})[0], 404)
        self.assertEqual(self.req("GET", "/api/tasks/")[0], 200)
        self.assertEqual(self.req("GET", "/api/tasks?x=1")[0], 200)

    def test_ids_not_reused(self):
        _, a = self.req("POST", "/api/tasks", {"title": "a"})
        self.req("DELETE", "/api/tasks/%d" % a["id"])
        _, b = self.req("POST", "/api/tasks", {"title": "b"})
        self.assertGreater(b["id"], a["id"])

    def test_index(self):
        s, body = self.req("GET", "/")
        self.assertEqual(s, 200)
        self.assertIn(b"/api/tasks", body)


if __name__ == "__main__":
    unittest.main()
