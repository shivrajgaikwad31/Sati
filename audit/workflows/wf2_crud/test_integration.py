"""End-to-end API tests over real HTTP against a real (temp-file) SQLite DB.

Run: python -m unittest -v
"""
import http.client
import json
import os
import tempfile
import threading
import unittest

from api import make_server
from tasks_repo import TaskRepository


class Base(unittest.TestCase):
    db_path = ":memory:"

    def start(self, path=None):
        self.repo = TaskRepository(path or self.db_path)
        self.server = make_server(self.repo, port=0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.repo.close()

    def setUp(self):
        self.start()
        self.addCleanup(self.stop)

    def req(self, method, path, body=None, raw=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        data = raw if raw is not None else (None if body is None else json.dumps(body))
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        payload = r.read()
        ctype = r.getheader("Content-Type", "")
        c.close()
        parsed = json.loads(payload) if payload and ctype.startswith("application/json") else payload
        return r.status, parsed, r


class ContractTests(Base):
    def test_create_response_shape_and_headers(self):
        s, t, r = self.req("POST", "/api/tasks", {"title": "  hi  "})
        self.assertEqual(s, 201)
        self.assertEqual(t, {"id": t["id"], "title": "hi", "done": False})
        self.assertTrue(r.getheader("Content-Type").startswith("application/json"))

    def test_create_with_done_true(self):
        s, t, _ = self.req("POST", "/api/tasks", {"title": "x", "done": True})
        self.assertEqual((s, t["done"]), (201, True))

    def test_delete_204_has_empty_body(self):
        _, t, _ = self.req("POST", "/api/tasks", {"title": "x"})
        s, body, r = self.req("DELETE", "/api/tasks/%d" % t["id"])
        self.assertEqual((s, body), (204, b""))

    def test_list_ordered_by_id(self):
        ids = [self.req("POST", "/api/tasks", {"title": str(i)})[1]["id"] for i in range(5)]
        listed = [t["id"] for t in self.req("GET", "/api/tasks")[1]]
        self.assertEqual(listed, ids)

    def test_ids_not_reused_after_delete(self):
        _, a, _ = self.req("POST", "/api/tasks", {"title": "a"})
        self.req("DELETE", "/api/tasks/%d" % a["id"])
        _, b, _ = self.req("POST", "/api/tasks", {"title": "b"})
        self.assertGreater(b["id"], a["id"])

    def test_trailing_slash_and_query_string(self):
        self.req("POST", "/api/tasks", {"title": "a"})
        self.assertEqual(len(self.req("GET", "/api/tasks/")[1]), 1)
        self.assertEqual(len(self.req("GET", "/api/tasks?x=1")[1]), 1)

    def test_unicode_title_roundtrip(self):
        title = "café ✓ \U0001F600"
        _, t, _ = self.req("POST", "/api/tasks", {"title": title})
        self.assertEqual(self.req("GET", "/api/tasks/%d" % t["id"])[1]["title"], title)

    def test_title_length_boundaries(self):
        self.assertEqual(self.req("POST", "/api/tasks", {"title": "x" * 200})[0], 201)
        self.assertEqual(self.req("POST", "/api/tasks", {"title": "x" * 201})[0], 400)
        self.assertEqual(self.req("POST", "/api/tasks", {"title": " " * 5})[0], 400)

    def test_error_body_has_error_key(self):
        s, body, _ = self.req("POST", "/api/tasks", {})
        self.assertEqual(s, 400)
        self.assertIn("error", body)

    def test_put_behaves_as_partial_update_alias(self):
        _, t, _ = self.req("POST", "/api/tasks", {"title": "a"})
        s, u, _ = self.req("PUT", "/api/tasks/%d" % t["id"], {"done": True})
        self.assertEqual((s, u["title"], u["done"]), (200, "a", True))


class ValidationTests(Base):
    def setUp(self):
        super().setUp()
        self.url = "/api/tasks/%d" % self.req("POST", "/api/tasks", {"title": "a"})[1]["id"]

    def test_wrong_types_rejected_on_create(self):
        for body in ({"title": 5}, {"title": None}, {"title": ["a"]},
                     {"title": "a", "done": 1}, {"title": "a", "done": None},
                     {"title": "a", "done": "true"}):
            with self.subTest(body=body):
                self.assertEqual(self.req("POST", "/api/tasks", body)[0], 400)

    def test_wrong_types_rejected_on_patch(self):
        for body in ({"title": 5}, {"done": "yes"}, {"done": 0}, {"title": ""}):
            with self.subTest(body=body):
                self.assertEqual(self.req("PATCH", self.url, body)[0], 400)

    def test_patch_null_values_rejected(self):
        # Contract: strict types. null must not be a silent no-op returning 200.
        for body in ({"title": None}, {"done": None}):
            with self.subTest(body=body):
                self.assertEqual(self.req("PATCH", self.url, body)[0], 400)

    def test_failed_patch_leaves_task_unchanged(self):
        before = self.req("GET", self.url)[1]
        self.req("PATCH", self.url, {"title": "ok", "done": "bad"})
        self.assertEqual(self.req("GET", self.url)[1], before)

    def test_malformed_bodies(self):
        for raw in ("", "{bad", "[1]", "null", '"s"', "\xff"):
            with self.subTest(raw=raw):
                self.assertEqual(self.req("POST", "/api/tasks", raw=raw)[0], 400)

    def test_oversized_body(self):
        self.assertEqual(
            self.req("POST", "/api/tasks", {"title": "x", "pad": "y" * 70000})[0], 400)

    def test_nonexistent_and_malformed_ids(self):
        for path in ("/api/tasks/99999", "/api/tasks/abc", "/api/tasks/-1", "/api/tasks/1.5"):
            for m in ("GET", "DELETE"):
                with self.subTest(path=path, method=m):
                    self.assertEqual(self.req(m, path)[0], 404)

    def test_huge_id_returns_404_not_dropped_connection(self):
        # sqlite3 raises OverflowError for ints > 2**63-1.
        for m in ("GET", "DELETE"):
            with self.subTest(method=m):
                self.assertEqual(self.req(m, "/api/tasks/" + "9" * 30)[0], 404)
        self.assertEqual(self.req("PATCH", "/api/tasks/" + "9" * 30, {"done": True})[0], 404)

    def test_unknown_routes_and_methods(self):
        self.assertEqual(self.req("GET", "/nope")[0], 404)
        self.assertEqual(self.req("POST", "/api/tasks/1", {"title": "a"})[0], 404)
        self.assertEqual(self.req("DELETE", "/api/tasks")[0], 404)
        self.assertEqual(self.req("PATCH", "/api/tasks", {"done": True})[0], 404)


class PersistenceAndConcurrencyTests(unittest.TestCase):
    def test_data_survives_server_restart(self):
        d = tempfile.mkdtemp()
        path = os.path.join(d, "t.db")

        def run(fn):
            repo = TaskRepository(path)
            srv = make_server(repo, port=0)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                fn(srv.server_address[1])
            finally:
                srv.shutdown()
                srv.server_close()
                repo.close()

        def call(port, method, p, body=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request(method, p, body=None if body is None else json.dumps(body))
            r = c.getresponse()
            data = r.read()
            c.close()
            return r.status, json.loads(data) if data else None

        run(lambda port: call(port, "POST", "/api/tasks", {"title": "keep", "done": True}))
        out = {}
        run(lambda port: out.update(res=call(port, "GET", "/api/tasks")))
        self.assertEqual(out["res"][0], 200)
        self.assertEqual([(t["title"], t["done"]) for t in out["res"][1]], [("keep", True)])
        try:
            os.remove(path)
            os.rmdir(d)
        except OSError:
            pass

    def test_concurrent_creates_get_unique_ids(self):
        repo = TaskRepository()
        srv = make_server(repo, port=0)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        ids, errors = [], []

        def worker():
            try:
                for _ in range(10):
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                    c.request("POST", "/api/tasks", body=json.dumps({"title": "t"}))
                    r = c.getresponse()
                    ids.append(json.loads(r.read())["id"])
                    c.close()
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        try:
            self.assertEqual(errors, [])
            self.assertEqual(len(ids), 80)
            self.assertEqual(len(set(ids)), 80)
            self.assertEqual(len(repo.list()), 80)
        finally:
            srv.shutdown()
            srv.server_close()
            repo.close()


class StaticPageTests(Base):
    def test_index_served_as_html_and_uses_api(self):
        s, body, r = self.req("GET", "/")
        self.assertEqual(s, 200)
        self.assertTrue(r.getheader("Content-Type").startswith("text/html"))
        self.assertIn(b"fetch(", body)
        self.assertIn(b"/api/tasks", body)

    def test_index_matches_api_contract(self):
        # Frontend should only use verbs the API supports.
        _, body, _ = self.req("GET", "/")
        text = body.decode("utf-8")
        for verb in ("POST", "PATCH", "DELETE"):
            self.assertIn(verb, text)


if __name__ == "__main__":
    unittest.main()
