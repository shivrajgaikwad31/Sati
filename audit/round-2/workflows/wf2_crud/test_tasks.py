"""Tests for tasks_repo and api. Run with: python -m unittest -v test_tasks"""
from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest

from pathlib import Path

from api import create_server, parse_create, parse_update, ApiError
from tasks_repo import MAX_TITLE_LENGTH, Task, TaskRepository

INDEX_HTML = Path(__file__).with_name("index.html")


class TaskRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository(":memory:")

    def tearDown(self):
        self.repo.close()

    def test_create_returns_task_with_id_and_defaults(self):
        task = self.repo.create("  Buy milk  ")
        self.assertEqual(task, Task(id=1, title="Buy milk", done=False))

    def test_get_returns_none_for_missing_id(self):
        self.assertIsNone(self.repo.get(999))

    def test_list_returns_tasks_in_id_order(self):
        a = self.repo.create("a")
        b = self.repo.create("b", done=True)
        self.assertEqual(self.repo.list(), [a, b])

    def test_update_partial_fields(self):
        task = self.repo.create("old")
        self.assertEqual(self.repo.update(task.id, done=True), Task(task.id, "old", True))
        self.assertEqual(self.repo.update(task.id, title="new"), Task(task.id, "new", True))
        self.assertEqual(self.repo.update(task.id, done=False), Task(task.id, "new", False))

    def test_update_missing_returns_none(self):
        self.assertIsNone(self.repo.update(42, title="x"))

    def test_delete(self):
        task = self.repo.create("x")
        self.assertTrue(self.repo.delete(task.id))
        self.assertFalse(self.repo.delete(task.id))
        self.assertIsNone(self.repo.get(task.id))

    def test_validation_rejects_bad_input(self):
        for bad in ("", "   ", None, 5, "x" * (MAX_TITLE_LENGTH + 1)):
            with self.subTest(title=bad), self.assertRaises(ValueError):
                self.repo.create(bad)
        with self.assertRaises(ValueError):
            self.repo.create("ok", done=1)
        self.assertEqual(self.repo.list(), [])

    def test_sql_injection_title_is_stored_literally(self):
        title = "x'); DROP TABLE tasks; --"
        task = self.repo.create(title)
        self.assertEqual(self.repo.get(task.id).title, title)

    def test_persists_to_file(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(os.remove, path)
        with TaskRepository(path) as repo:
            repo.create("persisted")
        with TaskRepository(path) as repo:
            self.assertEqual([t.title for t in repo.list()], ["persisted"])

    def test_update_without_fields_returns_current_task(self):
        task = self.repo.create("keep")
        self.assertEqual(self.repo.update(task.id), task)

    def test_update_invalid_values_raise_and_leave_task_unchanged(self):
        task = self.repo.create("keep")
        with self.assertRaises(ValueError):
            self.repo.update(task.id, title="   ")
        with self.assertRaises(ValueError):
            self.repo.update(task.id, done="yes")
        self.assertEqual(self.repo.get(task.id), task)

    def test_ids_are_not_reused_after_delete(self):
        first = self.repo.create("a")
        self.repo.delete(first.id)
        self.assertEqual(self.repo.create("b").id, first.id + 1)

    def test_title_at_max_length_is_accepted(self):
        task = self.repo.create("x" * MAX_TITLE_LENGTH)
        self.assertEqual(len(self.repo.get(task.id).title), MAX_TITLE_LENGTH)

    def test_concurrent_creates(self):
        threads = [threading.Thread(target=self.repo.create, args=(f"t{i}",)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.repo.list()), 20)


class PayloadParsingTests(unittest.TestCase):
    def test_parse_create(self):
        self.assertEqual(parse_create({"title": " a "}), ("a", False))
        self.assertEqual(parse_create({"title": "a", "done": True}), ("a", True))

    def test_parse_create_errors(self):
        for bad in ([], "x", {}, {"title": "a", "extra": 1}, {"title": ""},
                    {"title": "a", "done": "true"}, {"title": "a", "done": 0}):
            with self.subTest(payload=bad), self.assertRaises(ApiError):
                parse_create(bad)

    def test_parse_update(self):
        self.assertEqual(parse_update({"done": False}), {"done": False})
        self.assertEqual(parse_update({"title": "b", "done": True}), {"title": "b", "done": True})
        for bad in ({}, {"id": 3}, {"done": None}, {"title": 1}):
            with self.subTest(payload=bad), self.assertRaises(ApiError):
                parse_update(bad)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository(":memory:")
        self.server = create_server(self.repo, "127.0.0.1", 0, log_requests=False)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.repo.close()

    def request(self, method, path, body=None, raw=None, content_type="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        if data is not None:
            headers["Content-Type"] = content_type
        try:
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            payload = resp.read()
            parsed = json.loads(payload) if payload and "json" in resp.getheader("Content-Type", "") else payload
            return resp.status, parsed, resp
        finally:
            conn.close()

    def assertError(self, result, status):
        code, body, _ = result
        self.assertEqual(code, status)
        self.assertEqual(body["error"]["code"], status)
        self.assertIsInstance(body["error"]["message"], str)

    def test_full_crud_flow(self):
        status, body, _ = self.request("GET", "/api/tasks")
        self.assertEqual((status, body), (200, []))

        status, created, resp = self.request("POST", "/api/tasks", {"title": "Write tests"})
        self.assertEqual(status, 201)
        self.assertEqual(created, {"id": 1, "title": "Write tests", "done": False})
        self.assertEqual(resp.getheader("Location"), "/api/tasks/1")

        self.assertEqual(self.request("GET", "/api/tasks/1")[:2], (200, created))

        status, updated, _ = self.request("PATCH", "/api/tasks/1", {"done": True})
        self.assertEqual((status, updated["done"], updated["title"]), (200, True, "Write tests"))

        status, updated, _ = self.request("PUT", "/api/tasks/1", {"title": "Renamed"})
        self.assertEqual((status, updated["title"], updated["done"]), (200, "Renamed", True))

        self.assertEqual(self.request("GET", "/api/tasks")[1], [updated])

        status, body, _ = self.request("DELETE", "/api/tasks/1")
        self.assertEqual((status, body), (204, b""))
        self.assertError(self.request("GET", "/api/tasks/1"), 404)

    def test_missing_ids_return_404(self):
        self.assertError(self.request("GET", "/api/tasks/99"), 404)
        self.assertError(self.request("PATCH", "/api/tasks/99", {"done": True}), 404)
        self.assertError(self.request("DELETE", "/api/tasks/99"), 404)
        self.assertError(self.request("GET", "/api/nope"), 404)
        self.assertError(self.request("GET", "/api/tasks/abc"), 404)

    def test_validation_errors_return_400(self):
        self.assertError(self.request("POST", "/api/tasks", {"title": ""}), 400)
        self.assertError(self.request("POST", "/api/tasks", {"title": "a", "done": "yes"}), 400)
        self.assertError(self.request("POST", "/api/tasks", {"title": "a", "id": 7}), 400)
        self.assertError(self.request("POST", "/api/tasks", [1, 2]), 400)
        self.assertError(self.request("POST", "/api/tasks", raw=b"{not json"), 400)
        self.request("POST", "/api/tasks", {"title": "a"})
        self.assertError(self.request("PATCH", "/api/tasks/1", {}), 400)
        self.assertEqual(self.request("GET", "/api/tasks")[1], [{"id": 1, "title": "a", "done": False}])

    def test_wrong_content_type_returns_415(self):
        self.assertError(
            self.request("POST", "/api/tasks", raw=b'{"title":"a"}', content_type="text/plain"), 415
        )

    def test_body_too_large_returns_413(self):
        big = json.dumps({"title": "x" * (70 * 1024)}).encode()
        self.assertError(self.request("POST", "/api/tasks", raw=big), 413)

    def test_method_not_allowed_returns_405_with_allow(self):
        status, body, resp = self.request("DELETE", "/api/tasks")
        self.assertError((status, body, resp), 405)
        self.assertEqual(resp.getheader("Allow"), "GET, POST")
        self.assertError(self.request("POST", "/api/tasks/1", {"title": "a"}), 405)

    def test_serves_index_html(self):
        status, body, resp = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertTrue(resp.getheader("Content-Type").startswith("text/html"))
        self.assertIn(b"/api/tasks", body)
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")

    def test_trailing_slash_and_query_string_are_accepted(self):
        self.assertEqual(self.request("GET", "/api/tasks/")[0], 200)
        self.assertEqual(self.request("GET", "/api/tasks?filter=x")[0], 200)

    def test_content_type_with_charset_is_accepted(self):
        result = self.request(
            "POST", "/api/tasks", raw=b'{"title":"a"}',
            content_type="application/json; charset=utf-8",
        )
        self.assertEqual(result[0], 201)

    def test_create_with_done_true_and_trimmed_title(self):
        status, created, _ = self.request("POST", "/api/tasks", {"title": "  pad  ", "done": True})
        self.assertEqual((status, created["title"], created["done"]), (201, "pad", True))

    def test_error_responses_carry_security_headers(self):
        _, _, resp = self.request("GET", "/api/tasks/99")
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")

    def test_index_rejects_non_get(self):
        status, body, resp = self.request("POST", "/", {"title": "a"})
        self.assertError((status, body, resp), 405)
        self.assertEqual(resp.getheader("Allow"), "GET")

    def test_rejected_create_does_not_persist(self):
        self.request("POST", "/api/tasks", {"title": "a" * (MAX_TITLE_LENGTH + 1)})
        self.assertEqual(self.request("GET", "/api/tasks")[1], [])

    def test_index_html_calls_api_with_fetch(self):
        html = INDEX_HTML.read_text(encoding="utf-8")
        self.assertIn("fetch(", html)
        self.assertIn("/api/tasks", html)

    def test_unicode_title_round_trip(self):
        status, created, _ = self.request("POST", "/api/tasks", {"title": "Café ✓ 日本"})
        self.assertEqual(status, 201)
        self.assertEqual(self.request("GET", f"/api/tasks/{created['id']}")[1]["title"], "Café ✓ 日本")


if __name__ == "__main__":
    unittest.main()
