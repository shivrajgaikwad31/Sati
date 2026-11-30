"""Tests for tasks_repo and api. Run: python -m unittest -v"""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from api import MAX_BODY_BYTES, make_server
from tasks_repo import MAX_TITLE_LENGTH, TaskRepository


class RepoTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = TaskRepository(Path(self._tmp.name) / "t.db")


class TaskRepositoryTests(RepoTestCase):
    def test_create_returns_task_with_id_and_defaults(self):
        task = self.repo.create("  write tests ")
        self.assertEqual(task, {"id": task["id"], "title": "write tests", "done": False})

    def test_get_returns_none_for_missing_id(self):
        self.assertIsNone(self.repo.get(999))

    def test_get_returns_created_task(self):
        created = self.repo.create("a")
        self.assertEqual(self.repo.get(created["id"]), created)

    def test_list_returns_tasks_in_id_order(self):
        a, b = self.repo.create("a"), self.repo.create("b")
        self.assertEqual(self.repo.list(), [a, b])

    def test_list_empty(self):
        self.assertEqual(self.repo.list(), [])

    def test_update_title_and_done(self):
        t = self.repo.create("a")
        updated = self.repo.update(t["id"], title="b", done=True)
        self.assertEqual(updated, {"id": t["id"], "title": "b", "done": True})
        self.assertEqual(self.repo.get(t["id"]), updated)

    def test_update_is_partial(self):
        t = self.repo.create("a")
        self.assertEqual(self.repo.update(t["id"], done=True)["title"], "a")

    def test_update_missing_returns_none(self):
        self.assertIsNone(self.repo.update(42, title="x"))

    def test_delete_removes_task(self):
        t = self.repo.create("a")
        self.assertTrue(self.repo.delete(t["id"]))
        self.assertIsNone(self.repo.get(t["id"]))

    def test_delete_missing_returns_false(self):
        self.assertFalse(self.repo.delete(42))

    def test_ids_are_not_reused_after_delete(self):
        first = self.repo.create("a")
        self.repo.delete(first["id"])
        self.assertGreater(self.repo.create("b")["id"], first["id"])

    def test_rejects_invalid_titles(self):
        for bad in ("", "   ", None, 5, "x" * (MAX_TITLE_LENGTH + 1)):
            with self.subTest(title=bad), self.assertRaises(ValueError):
                self.repo.create(bad)

    def test_update_rejects_invalid_values(self):
        t = self.repo.create("a")
        with self.assertRaises(ValueError):
            self.repo.update(t["id"], title=" ")
        with self.assertRaises(ValueError):
            self.repo.update(t["id"], done="yes")

    def test_title_is_stored_literally_not_interpreted_as_sql(self):
        evil = "x'); DROP TABLE tasks;--"
        self.repo.create(evil)
        self.assertEqual(self.repo.list()[0]["title"], evil)

    def test_update_without_fields_returns_unchanged_task(self):
        t = self.repo.create("a")
        self.assertEqual(self.repo.update(t["id"]), t)
        self.assertIsNone(self.repo.update(999))

    def test_create_with_done_true_and_invalid_done(self):
        self.assertTrue(self.repo.create("a", done=True)["done"])
        with self.assertRaises(ValueError):
            self.repo.create("a", done=1)

    def test_title_at_max_length_is_accepted(self):
        title = "x" * MAX_TITLE_LENGTH
        self.assertEqual(self.repo.create(title)["title"], title)

    def test_data_persists_across_instances(self):
        self.repo.create("keep")
        again = TaskRepository(self.repo._db_path)
        self.assertEqual([t["title"] for t in again.list()], ["keep"])


class ApiTests(RepoTestCase):
    def setUp(self):
        super().setUp()
        self.server = make_server(self.repo, port=0)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, method, path, body=None, raw=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = dict(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body)
            hdrs["Content-Type"] = "application/json"
        try:
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            payload = resp.read()
        finally:
            conn.close()
        parsed = None
        if payload and "json" in (resp.getheader("Content-Type") or ""):
            parsed = json.loads(payload)
        return resp.status, parsed, resp, payload

    def assert_error(self, result, status, code):
        got_status, body, _, _ = result
        self.assertEqual(got_status, status)
        self.assertEqual(body["error"]["code"], code)
        self.assertTrue(body["error"]["message"])

    # --- happy paths ---
    def test_full_crud_flow(self):
        status, task, resp, _ = self.call("POST", "/api/tasks", {"title": "  buy milk "})
        self.assertEqual(status, 201)
        self.assertEqual(task["title"], "buy milk")
        self.assertFalse(task["done"])
        self.assertEqual(resp.getheader("Location"), f"/api/tasks/{task['id']}")
        url = f"/api/tasks/{task['id']}"

        self.assertEqual(self.call("GET", url)[:2], (200, task))
        self.assertEqual(self.call("GET", "/api/tasks")[:2], (200, [task]))

        status, patched, _, _ = self.call("PATCH", url, {"done": True})
        self.assertEqual((status, patched["done"], patched["title"]), (200, True, "buy milk"))

        status, put, _, _ = self.call("PUT", url, {"title": "buy oat milk"})
        self.assertEqual((status, put["title"], put["done"]), (200, "buy oat milk", True))

        status, body, _, payload = self.call("DELETE", url)
        self.assertEqual((status, body, payload), (204, None, b""))
        self.assert_error(self.call("GET", url), 404, "not_found")

    def test_list_empty_is_empty_array(self):
        self.assertEqual(self.call("GET", "/api/tasks")[:2], (200, []))

    def test_create_with_done_true(self):
        _, task, _, _ = self.call("POST", "/api/tasks", {"title": "x", "done": True})
        self.assertTrue(task["done"])

    def test_query_string_is_ignored(self):
        self.assertEqual(self.call("GET", "/api/tasks?x=1")[0], 200)

    # --- validation ---
    def test_create_rejects_bad_input(self):
        cases = [
            ({}, "invalid_body"),
            ({"done": True}, "invalid_title"),
            ({"title": ""}, "invalid_title"),
            ({"title": "   "}, "invalid_title"),
            ({"title": 5}, "invalid_title"),
            ({"title": "x" * (MAX_TITLE_LENGTH + 1)}, "invalid_title"),
            ({"title": "x", "done": "true"}, "invalid_done"),
            ({"title": "x", "done": 1}, "invalid_done"),
            ({"title": "x", "id": 5}, "unknown_field"),
            ([1, 2], "invalid_body"),
        ]
        for body, code in cases:
            with self.subTest(body=body):
                self.assert_error(self.call("POST", "/api/tasks", body), 400, code)
        self.assertEqual(self.repo.list(), [])

    def test_update_rejects_bad_input(self):
        t = self.repo.create("a")
        url = f"/api/tasks/{t['id']}"
        self.assert_error(self.call("PATCH", url, {}), 400, "invalid_body")
        self.assert_error(self.call("PATCH", url, {"done": "no"}), 400, "invalid_done")
        self.assert_error(self.call("PATCH", url, {"title": ""}), 400, "invalid_title")
        self.assertEqual(self.repo.get(t["id"]), t)

    def test_invalid_json_returns_400(self):
        self.assert_error(self.call("POST", "/api/tasks", raw="{nope"), 400, "invalid_json")

    def test_invalid_utf8_returns_400(self):
        self.assert_error(self.call("POST", "/api/tasks", raw=b"\xff\xfe"), 400, "invalid_json")

    def test_oversized_body_returns_413(self):
        # Declare an oversized Content-Length but send no body. The server
        # rejects from the header alone, so no unread bytes remain on the
        # socket and Windows cannot reset the connection before we read the
        # response (which made sending the full body flaky).
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("POST", "/api/tasks")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(MAX_BODY_BYTES + 1))
            conn.endheaders()
            resp = conn.getresponse()
            body = json.loads(resp.read())
        finally:
            conn.close()
        self.assertEqual(resp.status, 413)
        self.assertEqual(body["error"]["code"], "payload_too_large")
        self.assertEqual(self.repo.list(), [])

    def test_empty_body_returns_400(self):
        self.assert_error(self.call("POST", "/api/tasks"), 400, "invalid_json")

    def test_title_at_max_length_is_accepted_after_trim(self):
        title = "x" * MAX_TITLE_LENGTH
        status, task, _, _ = self.call("POST", "/api/tasks", {"title": f"  {title} "})
        self.assertEqual((status, task["title"]), (201, title))

    def test_index_html_alias_is_served(self):
        self.assertEqual(self.call("GET", "/index.html")[0], 200)

    def test_post_to_index_returns_405(self):
        self.assert_error(self.call("POST", "/", {"title": "x"}), 405, "method_not_allowed")

    def test_concurrent_creates_all_succeed(self):
        results = []

        def worker(n):
            results.append(self.call("POST", "/api/tasks", {"title": f"t{n}"})[0])

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(results, [201] * 10)
        self.assertEqual(len({t["id"] for t in self.repo.list()}), 10)

    # --- routing ---
    def test_missing_task_returns_404_for_each_method(self):
        for method, body in (("GET", None), ("PUT", {"done": True}),
                             ("PATCH", {"done": True}), ("DELETE", None)):
            with self.subTest(method=method):
                self.assert_error(self.call(method, "/api/tasks/999", body), 404, "not_found")

    def test_non_numeric_and_huge_ids_return_404(self):
        for path in ("/api/tasks/abc", "/api/tasks/-1", "/api/tasks/" + "9" * 40,
                     "/api/tasks/1/extra", "/nope"):
            with self.subTest(path=path):
                self.assert_error(self.call("GET", path), 404, "not_found")

    def test_wrong_method_returns_405_with_allow(self):
        result = self.call("DELETE", "/api/tasks")
        self.assert_error(result, 405, "method_not_allowed")
        self.assertEqual(result[2].getheader("Allow"), "GET, POST")
        result = self.call("POST", "/api/tasks/1", {"title": "x"})
        self.assert_error(result, 405, "method_not_allowed")
        self.assertIn("DELETE", result[2].getheader("Allow"))

    def test_error_responses_have_json_content_type(self):
        _, _, resp, _ = self.call("GET", "/api/tasks/999")
        self.assertIn("application/json", resp.getheader("Content-Type"))

    def test_responses_set_nosniff(self):
        _, _, resp, _ = self.call("GET", "/api/tasks")
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")

    def test_serves_index_html(self):
        status, _, resp, payload = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", resp.getheader("Content-Type"))
        self.assertIn(b"/api/tasks", payload)

    def test_server_error_does_not_leak_details(self):
        class Boom:
            def list(self):
                raise RuntimeError("secret internals")
        self.server.RequestHandlerClass.repo = Boom()
        status, body, _, payload = self.call("GET", "/api/tasks")
        self.assertEqual(status, 500)
        self.assertEqual(body["error"]["code"], "internal_error")
        self.assertNotIn(b"secret", payload)


if __name__ == "__main__":
    unittest.main()
