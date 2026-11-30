"""Integration tests: real HTTP server + real SQLite file, stdlib only."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from api import make_server
from tasks_repo import TaskRepository


class ServerCase(unittest.TestCase):
    def start(self, db_path):
        server = make_server(TaskRepository(db_path), port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join()

        self.addCleanup(stop)
        return server.server_address[1]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)  # runs after server stop (LIFO)
        self.db_path = Path(tmp.name) / "t.db"
        self.port = self.start(self.db_path)

    def request(self, method, path, body=None, raw=None, headers=None, port=None):
        conn = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=10)
        try:
            payload = raw if raw is not None else (
                None if body is None else json.dumps(body).encode())
            hdrs = {"Content-Type": "application/json"}
            hdrs.update(headers or {})
            conn.request(method, path, body=payload, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, resp.getheader("Content-Type"), data
        finally:
            conn.close()

    def json_call(self, method, path, body=None, **kw):
        status, _, data = self.request(method, path, body, **kw)
        return status, (json.loads(data) if data else None)


class ApiContractTests(ServerCase):
    def test_empty_list_is_json_array(self):
        self.assertEqual(self.json_call("GET", "/api/tasks"), (200, []))

    def test_post_returns_201_and_json_content_type(self):
        status, ctype, data = self.request("POST", "/api/tasks", {"title": " x "})
        self.assertEqual(status, 201)
        self.assertIn("application/json", ctype)
        self.assertEqual(json.loads(data)["title"], "x")

    def test_post_with_done_true(self):
        status, task = self.json_call("POST", "/api/tasks", {"title": "a", "done": True})
        self.assertEqual((status, task["done"]), (201, True))

    def test_list_preserves_creation_order(self):
        for t in ("c", "a", "b"):
            self.json_call("POST", "/api/tasks", {"title": t})
        _, tasks = self.json_call("GET", "/api/tasks")
        self.assertEqual([t["title"] for t in tasks], ["c", "a", "b"])

    def test_ids_not_reused_after_delete(self):
        _, first = self.json_call("POST", "/api/tasks", {"title": "a"})
        self.json_call("DELETE", f"/api/tasks/{first['id']}")
        _, second = self.json_call("POST", "/api/tasks", {"title": "b"})
        self.assertGreater(second["id"], first["id"])

    def test_delete_has_empty_body(self):
        _, t = self.json_call("POST", "/api/tasks", {"title": "a"})
        status, _, data = self.request("DELETE", f"/api/tasks/{t['id']}")
        self.assertEqual((status, data), (204, b""))

    def test_delete_twice_second_is_404(self):
        _, t = self.json_call("POST", "/api/tasks", {"title": "a"})
        self.assertEqual(self.json_call("DELETE", f"/api/tasks/{t['id']}")[0], 204)
        self.assertEqual(self.json_call("DELETE", f"/api/tasks/{t['id']}")[0], 404)

    def test_put_replaces_both_fields(self):
        _, t = self.json_call("POST", "/api/tasks", {"title": "a"})
        status, out = self.json_call(
            "PUT", f"/api/tasks/{t['id']}", {"title": "b", "done": True})
        self.assertEqual((status, out), (200, {"id": t["id"], "title": "b", "done": True}))

    def test_patch_empty_object_is_noop(self):
        _, t = self.json_call("POST", "/api/tasks", {"title": "a"})
        self.assertEqual(self.json_call("PATCH", f"/api/tasks/{t['id']}", {}), (200, t))

    def test_patch_missing_task_404(self):
        self.assertEqual(self.json_call("PATCH", "/api/tasks/12345", {"done": True})[0], 404)

    def test_patch_invalid_values_400_and_unchanged(self):
        _, t = self.json_call("POST", "/api/tasks", {"title": "a"})
        url = f"/api/tasks/{t['id']}"
        for bad in ({"done": 1}, {"done": "true"}, {"title": ""}, {"title": 5},
                    {"title": "x" * 201}):
            self.assertEqual(self.json_call("PATCH", url, bad)[0], 400, bad)
        self.assertEqual(self.json_call("GET", url), (200, t))

    def test_put_invalid_types_400(self):
        _, t = self.json_call("POST", "/api/tasks", {"title": "a"})
        url = f"/api/tasks/{t['id']}"
        self.assertEqual(self.json_call("PUT", url, {"title": "b", "done": 1})[0], 400)
        self.assertEqual(self.json_call("PUT", url, {"title": "b", "done": None})[0], 400)
        self.assertEqual(self.json_call("PUT", url, {"done": True})[0], 400)

    def test_title_length_boundary(self):
        self.assertEqual(self.json_call("POST", "/api/tasks", {"title": "x" * 200})[0], 201)
        self.assertEqual(self.json_call("POST", "/api/tasks", {"title": "x" * 201})[0], 400)

    def test_unicode_and_markup_round_trip_verbatim(self):
        title = "café ✓ <script>alert(1)</script> ' \" ; --"
        _, t = self.json_call("POST", "/api/tasks", {"title": title})
        self.assertEqual(self.json_call("GET", f"/api/tasks/{t['id']}")[1]["title"], title)

    def test_sql_injection_title_stored_literally(self):
        evil = "'); DROP TABLE tasks; --"
        self.json_call("POST", "/api/tasks", {"title": evil})
        _, tasks = self.json_call("GET", "/api/tasks")
        self.assertEqual([t["title"] for t in tasks], [evil])

    def test_query_string_ignored(self):
        self.assertEqual(self.json_call("GET", "/api/tasks?x=1")[0], 200)

    def test_unknown_paths_404(self):
        for path in ("/api", "/api/tasks/", "/api/tasks/1/2", "/api/tasks/-1",
                     "/api/tasks/1.5", "/api/other", "/index.htm"):
            self.assertEqual(self.json_call("GET", path)[0], 404, path)

    def test_id_zero_and_max_boundaries_404(self):
        for tid in (0, 2**63 - 1, 2**63, 10**30):
            self.assertEqual(self.json_call("GET", f"/api/tasks/{tid}")[0], 404, tid)
            self.assertEqual(self.json_call("DELETE", f"/api/tasks/{tid}")[0], 404, tid)

    def test_wrong_method_405_with_json_error(self):
        for method, path in (("DELETE", "/api/tasks"), ("PUT", "/api/tasks"),
                             ("PATCH", "/api/tasks"), ("POST", "/api/tasks/1"),
                             ("POST", "/")):
            status, ctype, data = self.request(method, path, {"title": "a"})
            self.assertEqual(status, 405, (method, path))
            self.assertIn("error", json.loads(data))

    def test_errors_are_json_with_error_key(self):
        for method, path, body in (("GET", "/nope", None),
                                   ("POST", "/api/tasks", {}),
                                   ("GET", "/api/tasks/99", None)):
            status, ctype, data = self.request(method, path, body)
            self.assertGreaterEqual(status, 400)
            self.assertIn("application/json", ctype)
            self.assertIsInstance(json.loads(data)["error"], str)

    def test_malformed_bodies_400(self):
        for raw in (b"{bad", b"[1]", b'"s"', b"null", b"\xff\xfe", b""):
            self.assertEqual(self.json_call("POST", "/api/tasks", raw=raw)[0], 400, raw)

    def test_invalid_content_length_400(self):
        status, _, _ = self._raw_bad_length()
        self.assertEqual(status, 400)

    def _raw_bad_length(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest("POST", "/api/tasks")
            conn.putheader("Content-Length", "abc")
            conn.endheaders()
            resp = conn.getresponse()
            return resp.status, None, resp.read()
        finally:
            conn.close()

    def test_head_index_has_no_body(self):
        status, ctype, data = self.request("HEAD", "/")
        self.assertEqual((status, data), (200, b""))
        self.assertIn("text/html", ctype)

    def test_index_served_at_both_paths_and_uses_fetch(self):
        for path in ("/", "/index.html"):
            status, ctype, data = self.request("GET", path)
            self.assertEqual(status, 200)
            self.assertIn("text/html", ctype)
            self.assertIn(b"fetch(", data)
            self.assertIn(b"/api/tasks", data)

    def test_frontend_methods_match_api(self):
        """index.html uses POST/PATCH/DELETE; each must work against the API."""
        html = (Path(__file__).with_name("index.html")).read_text(encoding="utf-8")
        for method in ("POST", "PATCH", "DELETE"):
            self.assertIn(method, html)
        _, t = self.json_call("POST", "/api/tasks", {"title": "a"})
        self.assertEqual(self.json_call("PATCH", f"/api/tasks/{t['id']}", {"done": True})[0], 200)
        self.assertEqual(self.json_call("DELETE", f"/api/tasks/{t['id']}")[0], 204)


class PersistenceAndConcurrencyTests(ServerCase):
    def test_data_survives_server_restart(self):
        _, t = self.json_call("POST", "/api/tasks", {"title": "keep"})
        second_port = self.start(self.db_path)  # second server, same file
        self.assertEqual(
            self.json_call("GET", f"/api/tasks/{t['id']}", port=second_port), (200, t))

    def test_api_writes_visible_via_repository(self):
        _, t = self.json_call("POST", "/api/tasks", {"title": "a"})
        self.json_call("PATCH", f"/api/tasks/{t['id']}", {"done": True})
        self.assertEqual(TaskRepository(self.db_path).get(t["id"])["done"], True)

    def test_repository_writes_visible_via_api(self):
        t = TaskRepository(self.db_path).create("direct")
        self.assertEqual(self.json_call("GET", f"/api/tasks/{t['id']}"), (200, t))

    def test_concurrent_creates_all_succeed_with_unique_ids(self):
        results, lock = [], threading.Lock()

        def worker(n):
            out = self.json_call("POST", "/api/tasks", {"title": f"t{n}"})
            with lock:
                results.append(out)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(10)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual([s for s, _ in results], [201] * 10)
        ids = {t["id"] for _, t in results}
        self.assertEqual(len(ids), 10)
        self.assertEqual(len(self.json_call("GET", "/api/tasks")[1]), 10)


if __name__ == "__main__":
    unittest.main()
