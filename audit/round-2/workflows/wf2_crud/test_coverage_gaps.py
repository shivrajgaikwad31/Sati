"""Extra tests closing coverage gaps found in test_tasks.py (stdlib unittest)."""

import contextlib
import http.client
import io
import json
import sqlite3
import threading
import unittest
from pathlib import Path
from unittest import mock

import api
from tasks_repo import MAX_TITLE_LENGTH, TaskRepository


class RepositoryGapTests(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository(":memory:")
        self.addCleanup(self.repo.close)

    def test_title_of_exactly_max_length_is_accepted(self):
        title = "x" * MAX_TITLE_LENGTH
        self.assertEqual(self.repo.create(title)["title"], title)

    def test_padding_does_not_count_toward_max_length(self):
        title = "  " + "x" * MAX_TITLE_LENGTH + "  "
        self.assertEqual(len(self.repo.create(title)["title"]), MAX_TITLE_LENGTH)

    def test_update_can_set_done_back_to_false(self):
        task = self.repo.create("a", done=True)
        updated = self.repo.update(task["id"], done=False)
        self.assertIs(updated["done"], False)
        self.assertIs(self.repo.get(task["id"])["done"], False)

    def test_update_with_no_fields_returns_task_unchanged(self):
        task = self.repo.create("a", done=True)
        self.assertEqual(self.repo.update(task["id"]), task)

    def test_update_trims_title(self):
        task = self.repo.create("a")
        self.assertEqual(self.repo.update(task["id"], title="  b ")["title"], "b")

    def test_list_empty_and_get_returns_bool_type(self):
        self.assertEqual(self.repo.list(), [])
        task = self.repo.create("a")
        self.assertIs(self.repo.get(task["id"])["done"], False)

    def test_concurrent_creates_all_succeed_with_unique_ids(self):
        ids, errors = [], []

        def work():
            try:
                ids.append(self.repo.create("t")["id"])
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=work) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(len(set(ids)), 20)

    def test_use_after_close_raises(self):
        repo = TaskRepository(":memory:")
        repo.close()
        with self.assertRaises(sqlite3.ProgrammingError):
            repo.list()


class ApiGapTests(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository(":memory:")
        self.server = api.create_server(self.repo, port=0, quiet=True)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self._stop, thread)

    def _stop(self, thread):
        self.server.shutdown()
        self.server.server_close()
        thread.join(timeout=5)
        self.repo.close()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            data = json.dumps(body).encode() if body is not None else None
            hdrs = dict(headers or {})
            if data is not None:
                hdrs.setdefault("Content-Type", "application/json")
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, resp, raw

        finally:
            conn.close()

    def raw_post(self, headers):
        """POST with hand-set headers and no body."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest("POST", "/api/tasks")
            for key, value in headers.items():
                conn.putheader(key, value)
            conn.endheaders()
            return conn.getresponse().status
        finally:
            conn.close()

    # ---- request framing ----
    def test_missing_content_length_is_411(self):
        self.assertEqual(self.raw_post({"Content-Type": "application/json"}), 411)

    def test_non_integer_content_length_is_400(self):
        status = self.raw_post(
            {"Content-Type": "application/json", "Content-Length": "abc"}
        )
        self.assertEqual(status, 400)

    def test_negative_content_length_is_400(self):
        status = self.raw_post(
            {"Content-Type": "application/json", "Content-Length": "-5"}
        )
        self.assertEqual(status, 400)

    def test_content_type_with_charset_is_accepted(self):
        status, _, _ = self.request(
            "POST",
            "/api/tasks",
            {"title": "x"},
            {"Content-Type": "application/json; charset=utf-8"},
        )
        self.assertEqual(status, 201)

    def test_non_utf8_body_is_400(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(
                "POST",
                "/api/tasks",
                body=b"\xff\xfe",
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(conn.getresponse().status, 400)
        finally:
            conn.close()

    # ---- validation ----
    def test_create_with_done_true_persists(self):
        status, _, raw = self.request("POST", "/api/tasks", {"title": "a", "done": True})
        self.assertEqual(status, 201)
        self.assertIs(json.loads(raw)["done"], True)

    def test_unknown_field_rejected_on_put_and_patch(self):
        _, _, raw = self.request("POST", "/api/tasks", {"title": "a"})
        task_id = json.loads(raw)["id"]
        body = {"title": "b", "done": True, "id": 7}
        for method in ("PUT", "PATCH"):
            with self.subTest(method=method):
                status, _, _ = self.request(method, f"/api/tasks/{task_id}", body)
                self.assertEqual(status, 400)

    def test_null_values_rejected_on_patch(self):
        _, _, raw = self.request("POST", "/api/tasks", {"title": "a"})
        task_id = json.loads(raw)["id"]
        for body in ({"title": None}, {"done": None}):
            with self.subTest(body=body):
                status, _, _ = self.request("PATCH", f"/api/tasks/{task_id}", body)
                self.assertEqual(status, 400)

    # ---- routing ----
    def test_405_for_wrong_method_on_each_route(self):
        cases = [
            ("DELETE", "/api/tasks", {"GET", "POST"}),
            ("POST", "/api/tasks/1", {"GET", "PUT", "PATCH", "DELETE"}),
            ("POST", "/", {"GET"}),
        ]
        for method, path, allowed in cases:
            with self.subTest(method=method, path=path):
                status, resp, _ = self.request(method, path, {"title": "x"})
                self.assertEqual(status, 405)
                self.assertEqual(
                    {m.strip() for m in resp.getheader("Allow").split(",")}, allowed
                )

    def test_index_html_alias_serves_page(self):
        status, resp, _ = self.request("GET", "/index.html")
        self.assertEqual(status, 200)
        self.assertIn("text/html", resp.getheader("Content-Type"))

    def test_missing_index_file_is_404_json(self):
        with mock.patch.object(api, "INDEX_FILE", Path("does-not-exist.html")):
            status, _, raw = self.request("GET", "/")
        self.assertEqual(status, 404)
        self.assertIn("error", json.loads(raw))

    def test_security_headers_present_on_api_responses(self):
        _, resp, _ = self.request("GET", "/api/tasks")
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")

    # ---- error handling ----
    def test_unexpected_repo_failure_returns_generic_500(self):
        self.repo.close()  # every later repo call raises ProgrammingError
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            status, _, raw = self.request("GET", "/api/tasks")
        self.assertEqual(status, 500)
        self.assertEqual(json.loads(raw), {"error": "internal server error"})
        self.assertNotIn(b"sqlite", raw.lower())

    @unittest.expectedFailure
    def test_huge_id_should_be_404_not_500(self):
        """DEFECT: ids above 2**63-1 raise OverflowError in sqlite3 -> 500.

        Remove expectedFailure once api.py maps such ids to 404.
        """
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            status, _, _ = self.request("GET", "/api/tasks/" + "9" * 25)
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
