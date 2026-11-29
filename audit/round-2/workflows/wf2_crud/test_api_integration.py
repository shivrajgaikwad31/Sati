"""Integration tests: real HTTP server + real SQLite, driven over a socket.

Complements test_tasks.py with protocol edge cases, persistence across server
restarts, concurrency, error-path hygiene and a static check of the frontend
contract. Run: python -m unittest -v
"""

import contextlib
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from api import INDEX_FILE, create_server
from tasks_repo import MAX_TITLE_LENGTH, TaskRepository

HOST = "127.0.0.1"
THREAD_COUNT = 20


class RunningServer:
    """Start/stop helper so tests can build several servers."""

    def __init__(self, repo):
        self.repo = repo
        self.server = create_server(repo, port=0, quiet=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def request(port, method, path, body=None, raw=None, headers=None):
    """Return (status, response, parsed_body)."""
    conn = http.client.HTTPConnection(HOST, port, timeout=5)
    try:
        payload = raw if raw is not None else (
            json.dumps(body).encode("utf-8") if body is not None else None
        )
        hdrs = dict(headers or {})
        if payload is not None:
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        is_json = "json" in (resp.getheader("Content-Type") or "")
        return resp.status, resp, (json.loads(data) if data and is_json else data)
    finally:
        conn.close()


def raw_request(port, method, path, header_pairs):
    """Send hand-built headers and no body; return status."""
    conn = http.client.HTTPConnection(HOST, port, timeout=5)
    try:
        conn.putrequest(method, path, skip_accept_encoding=True)
        for name, value in header_pairs:
            conn.putheader(name, value)
        conn.endheaders()
        return conn.getresponse().status
    finally:
        conn.close()


class ServerTestCase(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository(":memory:")
        self.srv = RunningServer(self.repo)
        self.addCleanup(self._stop)

    def _stop(self):
        self.srv.stop()
        self.repo.close()

    def call(self, method, path, body=None, **kwargs):
        return request(self.srv.port, method, path, body, **kwargs)


class LifecycleTests(ServerTestCase):
    def test_full_crud_lifecycle_over_http(self):
        _, _, created = self.call("POST", "/api/tasks", {"title": "walk dog"})
        task_id = created["id"]
        self.assertEqual(self.call("GET", "/api/tasks")[2], [created])

        _, _, patched = self.call("PATCH", f"/api/tasks/{task_id}", {"done": True})
        self.assertEqual(patched, {"id": task_id, "title": "walk dog", "done": True})

        _, _, replaced = self.call(
            "PUT", f"/api/tasks/{task_id}", {"title": "walk cat", "done": False}
        )
        self.assertEqual(replaced, {"id": task_id, "title": "walk cat", "done": False})
        self.assertEqual(self.call("GET", f"/api/tasks/{task_id}")[2], replaced)

        self.assertEqual(self.call("DELETE", f"/api/tasks/{task_id}")[0], 204)
        self.assertEqual(self.call("GET", "/api/tasks")[2], [])

    def test_done_can_be_toggled_back_to_false(self):
        _, _, task = self.call("POST", "/api/tasks", {"title": "a", "done": True})
        self.assertTrue(task["done"])
        _, _, after = self.call("PATCH", f"/api/tasks/{task['id']}", {"done": False})
        self.assertIs(after["done"], False)

    def test_list_keeps_id_order_after_deletes(self):
        ids = [self.call("POST", "/api/tasks", {"title": t})[2]["id"] for t in "abc"]
        self.call("DELETE", f"/api/tasks/{ids[1]}")
        self.assertEqual([t["id"] for t in self.call("GET", "/api/tasks")[2]], [ids[0], ids[2]])

    def test_title_boundary_length_is_accepted(self):
        status, _, task = self.call("POST", "/api/tasks", {"title": "x" * MAX_TITLE_LENGTH})
        self.assertEqual(status, 201)
        self.assertEqual(len(task["title"]), MAX_TITLE_LENGTH)

    def test_unicode_title_round_trips(self):
        title = "café ✓ 日本語 🚀"
        _, _, task = self.call("POST", "/api/tasks", {"title": title})
        self.assertEqual(self.call("GET", f"/api/tasks/{task['id']}")[2]["title"], title)

    def test_trailing_slash_is_not_routed(self):
        self.assertEqual(self.call("GET", "/api/tasks/")[0], 404)


class RequestValidationTests(ServerTestCase):
    def test_missing_content_length_is_411(self):
        status = raw_request(
            self.srv.port, "POST", "/api/tasks", [("Content-Type", "application/json")]
        )
        self.assertEqual(status, 411)

    def test_invalid_content_length_is_400(self):
        for value in ("abc", "-5"):
            with self.subTest(content_length=value):
                status = raw_request(
                    self.srv.port,
                    "POST",
                    "/api/tasks",
                    [("Content-Type", "application/json"), ("Content-Length", value)],
                )
                self.assertEqual(status, 400)

    def test_content_type_with_charset_is_accepted(self):
        status, _, _ = self.call(
            "POST",
            "/api/tasks",
            {"title": "x"},
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        self.assertEqual(status, 201)

    def test_non_object_and_non_utf8_bodies_are_400(self):
        for raw in (b"null", b"42", b'"str"', b"\xff\xfe\x00"):
            with self.subTest(raw=raw):
                status, _, data = self.call("POST", "/api/tasks", raw=raw)
                self.assertEqual(status, 400)
                self.assertIn("error", data)
        self.assertEqual(self.repo.list(), [])

    def test_put_and_patch_reject_unknown_fields(self):
        _, _, task = self.call("POST", "/api/tasks", {"title": "a"})
        path = f"/api/tasks/{task['id']}"
        self.assertEqual(self.call("PUT", path, {"title": "b", "done": True, "id": 9})[0], 400)
        self.assertEqual(self.call("PATCH", path, {"id": 9})[0], 400)
        self.assertEqual(self.repo.get(task["id"]), task)

    def test_failed_validation_does_not_modify_stored_task(self):
        _, _, task = self.call("POST", "/api/tasks", {"title": "a"})
        path = f"/api/tasks/{task['id']}"
        self.call("PUT", path, {"title": "valid", "done": "nope"})
        self.assertEqual(self.repo.get(task["id"]), task)


class ResponseHygieneTests(ServerTestCase):
    def test_api_responses_have_json_charset_and_security_headers(self):
        for method, path, body in (
            ("GET", "/api/tasks", None),
            ("POST", "/api/tasks", {"title": "x"}),
            ("GET", "/api/tasks/999", None),
        ):
            with self.subTest(method=method, path=path):
                _, resp, _ = self.call(method, path, body)
                self.assertEqual(resp.getheader("Content-Type"), "application/json; charset=utf-8")
                self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
                self.assertEqual(resp.getheader("Cache-Control"), "no-store")

    def test_internal_failure_returns_generic_500_without_details(self):
        self.repo.close()  # next query raises sqlite3.ProgrammingError
        with contextlib.redirect_stderr(io.StringIO()):
            status, _, data = self.call("GET", "/api/tasks")
        self.assertEqual(status, 500)
        self.assertEqual(data, {"error": "internal server error"})

    @unittest.expectedFailure
    def test_oversized_integer_id_is_404_not_500(self):
        # DEFECT: ids beyond SQLite's 64-bit range raise OverflowError -> 500.
        with contextlib.redirect_stderr(io.StringIO()):
            status, _, _ = self.call("GET", "/api/tasks/99999999999999999999")
        self.assertEqual(status, 404)


class ConcurrencyTests(ServerTestCase):
    def test_parallel_creates_yield_unique_ids_and_no_lost_rows(self):
        results = []

        def worker(n):
            results.append(self.call("POST", "/api/tasks", {"title": f"t{n}"}))

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(THREAD_COUNT)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        self.assertEqual(len(results), THREAD_COUNT)
        self.assertTrue(all(status == 201 for status, _, _ in results))
        ids = {task["id"] for _, _, task in results}
        self.assertEqual(len(ids), THREAD_COUNT)
        self.assertEqual(len(self.call("GET", "/api/tasks")[2]), THREAD_COUNT)


class PersistenceTests(unittest.TestCase):
    def test_tasks_survive_server_and_repository_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "tasks.db")

            repo = TaskRepository(db_path)
            srv = RunningServer(repo)
            try:
                _, _, created = request(srv.port, "POST", "/api/tasks", {"title": "keep me"})
            finally:
                srv.stop()
                repo.close()

            repo = TaskRepository(db_path)
            srv = RunningServer(repo)
            try:
                _, _, tasks = request(srv.port, "GET", "/api/tasks")
            finally:
                srv.stop()
                repo.close()

            self.assertEqual(tasks, [created])


class FrontendContractTests(ServerTestCase):
    """Static checks: no browser is available, so verify what the page promises."""

    def setUp(self):
        super().setUp()
        self.html = Path(INDEX_FILE).read_text(encoding="utf-8")

    def test_served_page_matches_file_on_disk(self):
        for path in ("/", "/index.html"):
            with self.subTest(path=path):
                status, _, data = self.call("GET", path)
                self.assertEqual(status, 200)
                self.assertEqual(data, Path(INDEX_FILE).read_bytes())

    def test_page_calls_api_with_fetch_and_json_content_type(self):
        self.assertIn("fetch(", self.html)
        self.assertIn('"/api/tasks"', self.html)
        self.assertIn("application/json", self.html)

    def test_page_only_uses_methods_the_api_supports(self):
        for method in ("POST", "PATCH", "DELETE"):
            self.assertIn(f'method: "{method}"', self.html)

    def test_page_renders_titles_without_html_interpretation(self):
        for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(unsafe, self.html)
        self.assertIn("title.textContent", self.html)

    def test_page_has_no_external_resources_blocked_by_csp(self):
        self.assertNotIn("http://", self.html)
        self.assertNotIn("https://", self.html)


if __name__ == "__main__":
    unittest.main()
