"""API tests. The server binds to 127.0.0.1 on an OS-assigned port (loopback only)."""

import http.client
import io
import json
import threading
import unittest

from api import MAX_BODY_BYTES, ApiError, make_server, parse_json_body
from tasks_repo import TaskRepository


class ParseJsonBodyTest(unittest.TestCase):
    def parse(self, raw, content_type="application/json", length=None):
        length = str(len(raw)) if length is None else length
        return parse_json_body(content_type, length, io.BytesIO(raw))

    def assert_status(self, status, **kwargs):
        with self.assertRaises(ApiError) as ctx:
            self.parse(**kwargs)
        self.assertEqual(ctx.exception.status, status)

    def test_valid_object(self):
        self.assertEqual(self.parse(b'{"title": "a"}'), {"title": "a"})

    def test_content_type_with_charset_is_accepted(self):
        self.assertEqual(self.parse(b"{}", content_type="application/json; charset=utf-8"), {})

    def test_wrong_or_missing_content_type(self):
        self.assert_status(415, raw=b"{}", content_type="text/plain")
        self.assert_status(415, raw=b"{}", content_type=None)

    def test_body_too_large_is_rejected_before_reading(self):
        self.assert_status(413, raw=b"{}", length=str(MAX_BODY_BYTES + 1))

    def test_missing_or_bad_length(self):
        self.assert_status(400, raw=b"", length="0")
        self.assert_status(400, raw=b"{}", length="abc")

    def test_invalid_json_and_non_object(self):
        self.assert_status(400, raw=b"{not json")
        self.assert_status(400, raw=b"\xff\xfe")
        self.assert_status(400, raw=b"[1, 2]")
        self.assert_status(400, raw=b'"text"')


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository(":memory:")
        self.server = make_server("127.0.0.1", 0, self.repo, quiet=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.repo.close()

    def request(self, method, path, body=None, raw=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        send_headers = {}
        data = raw
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            send_headers["Content-Type"] = "application/json"
        send_headers.update(headers or {})
        try:
            conn.request(method, path, body=data, headers=send_headers)
            resp = conn.getresponse()
            payload = resp.read()
        finally:
            conn.close()
        content_type = resp.getheader("Content-Type", "")
        if payload and content_type.startswith("application/json"):
            payload = json.loads(payload)
        return resp, payload

    def create(self, title="task", **extra):
        resp, data = self.request("POST", "/api/tasks", {"title": title, **extra})
        self.assertEqual(resp.status, 201, data)
        return data

    def assert_error(self, resp, data, status):
        self.assertEqual(resp.status, status, data)
        self.assertIsInstance(data, dict)
        self.assertIsInstance(data.get("error"), str)

    # ---- happy path ---------------------------------------------------

    def test_list_empty(self):
        resp, data = self.request("GET", "/api/tasks")
        self.assertEqual(resp.status, 200)
        self.assertEqual(data, [])
        self.assertTrue(resp.getheader("Content-Type").startswith("application/json"))
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")

    def test_create_returns_201_with_location(self):
        resp, data = self.request("POST", "/api/tasks", {"title": "  Write tests "})
        self.assertEqual(resp.status, 201)
        self.assertEqual(data, {"id": 1, "title": "Write tests", "done": False})
        self.assertEqual(resp.getheader("Location"), "/api/tasks/1")

    def test_full_crud_flow(self):
        task = self.create("first")
        resp, data = self.request("GET", f"/api/tasks/{task['id']}")
        self.assertEqual((resp.status, data), (200, task))

        resp, data = self.request("PATCH", f"/api/tasks/{task['id']}", {"done": True})
        self.assertEqual((resp.status, data), (200, {**task, "done": True}))

        resp, data = self.request("PATCH", f"/api/tasks/{task['id']}", {"title": "renamed"})
        self.assertEqual(data, {"id": task["id"], "title": "renamed", "done": True})

        resp, data = self.request("GET", "/api/tasks")
        self.assertEqual(data, [{"id": task["id"], "title": "renamed", "done": True}])

        resp, data = self.request("DELETE", f"/api/tasks/{task['id']}")
        self.assertEqual((resp.status, data), (204, b""))

        resp, data = self.request("GET", f"/api/tasks/{task['id']}")
        self.assert_error(resp, data, 404)

    def test_trailing_slash_and_query_string_are_tolerated(self):
        self.create("a")
        resp, data = self.request("GET", "/api/tasks/?x=1")
        self.assertEqual((resp.status, len(data)), (200, 1))

    def test_index_is_served(self):
        resp, data = self.request("GET", "/")
        self.assertEqual(resp.status, 200)
        self.assertTrue(resp.getheader("Content-Type").startswith("text/html"))
        self.assertIn(b"/api/tasks", data)

    # ---- validation ---------------------------------------------------

    def test_create_validation_errors(self):
        cases = [
            {},
            {"title": ""},
            {"title": "   "},
            {"title": 123},
            {"title": "a" * 201},
            {"title": "a", "done": 1},
            {"title": "a", "done": "true"},
            {"title": "a", "done": None},
            {"title": "a", "id": 7},
        ]
        for body in cases:
            with self.subTest(body=body):
                resp, data = self.request("POST", "/api/tasks", body)
                self.assert_error(resp, data, 400)
        self.assertEqual(self.repo.list(), [])

    def test_create_rejects_non_json(self):
        resp, data = self.request("POST", "/api/tasks", raw=b"{bad", headers={"Content-Type": "application/json"})
        self.assert_error(resp, data, 400)
        resp, data = self.request("POST", "/api/tasks", raw=b"title=x",
                                  headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assert_error(resp, data, 415)

    def test_patch_validation_errors(self):
        task = self.create("keep")
        for body in [{}, {"done": 1}, {"title": ""}, {"title": None}, {"done": None}, {"extra": 1}]:
            with self.subTest(body=body):
                resp, data = self.request("PATCH", f"/api/tasks/{task['id']}", body)
                self.assert_error(resp, data, 400)
        self.assertEqual(self.repo.get(task["id"]).to_dict(), task)

    def test_patch_without_body(self):
        task = self.create()
        resp, data = self.request("PATCH", f"/api/tasks/{task['id']}", headers={"Content-Type": "application/json"})
        self.assert_error(resp, data, 400)

    # ---- not found / method not allowed ------------------------------

    def test_missing_task_returns_404(self):
        for method, body in [("GET", None), ("PATCH", {"done": True}), ("DELETE", None)]:
            with self.subTest(method=method):
                resp, data = self.request(method, "/api/tasks/999", body)
                self.assert_error(resp, data, 404)

    def test_unknown_paths_return_404(self):
        for path in ["/nope", "/api/tasks/abc", "/api/tasks/0", "/api/tasks/1/extra",
                     "/api/tasks/99999999999999999999"]:
            with self.subTest(path=path):
                resp, data = self.request("GET", path)
                self.assert_error(resp, data, 404)

    def test_method_not_allowed_sets_allow_header(self):
        task = self.create()
        cases = [
            ("DELETE", "/api/tasks", "GET, POST"),
            ("PUT", "/api/tasks", "GET, POST"),
            ("PUT", f"/api/tasks/{task['id']}", "GET, PATCH, DELETE"),
            ("POST", f"/api/tasks/{task['id']}", "GET, PATCH, DELETE"),
            ("POST", "/", "GET"),
        ]
        for method, path, allow in cases:
            with self.subTest(method=method, path=path):
                resp, data = self.request(method, path, {"title": "x"})
                self.assert_error(resp, data, 405)
                self.assertEqual(resp.getheader("Allow"), allow)

    def test_titles_are_returned_as_data_not_markup(self):
        payload = "<img src=x onerror=alert(1)>"
        task = self.create(payload)
        self.assertEqual(task["title"], payload)


if __name__ == "__main__":
    unittest.main()
