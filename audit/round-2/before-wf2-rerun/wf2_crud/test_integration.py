"""End-to-end integration tests: real HTTP server + SQLite + served index.html.

Run with: python -m unittest -v test_integration
Complements test_tasks.py; focuses on cross-layer behaviour and the contract
the index.html frontend relies on.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from api import create_server
from tasks_repo import MAX_TITLE_LENGTH, TaskRepository

JSON = "application/json"


class LiveServer:
    """Context-managed API server on an ephemeral localhost port."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.repo = TaskRepository(db_path)
        self.server = create_server(self.repo, "127.0.0.1", 0, log_requests=False)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "LiveServer":
        self.thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.repo.close()

    def request(self, method: str, path: str, body: object = None,
                raw: Optional[bytes] = None, content_type: str = JSON):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        headers = {"Content-Type": content_type} if data is not None else {}
        try:
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            payload = resp.read()
            is_json = payload and "json" in (resp.getheader("Content-Type") or "")
            return resp.status, (json.loads(payload) if is_json else payload), resp
        finally:
            conn.close()

    def raw_socket(self, data: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(data)
            chunks = []
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
        return b"".join(chunks)


class ApiIntegrationBase(unittest.TestCase):
    def setUp(self) -> None:
        self.live = LiveServer()
        self.live.__enter__()
        self.addCleanup(self.live.__exit__, None, None, None)

    def req(self, *args, **kwargs):
        return self.live.request(*args, **kwargs)


class FrontendContractTests(ApiIntegrationBase):
    """Replays exactly the calls index.html makes and checks what it reads back."""

    def test_index_is_served_and_calls_api_with_fetch(self):
        status, body, resp = self.req("GET", "/")
        self.assertEqual(status, 200)
        html = body.decode("utf-8")
        self.assertIn("fetch(", html)
        self.assertIn('"/api/tasks"', html)
        self.assertIn('"PATCH"', html)
        self.assertIn('"DELETE"', html)
        self.assertNotIn("innerHTML", html)  # titles must be rendered via textContent
        self.assertEqual(self.req("GET", "/index.html")[0], 200)

    def test_frontend_request_sequence(self):
        # load() on empty DB -> array
        self.assertEqual(self.req("GET", "/api/tasks")[:2], (200, []))
        # add form -> POST {title}
        status, task, _ = self.req("POST", "/api/tasks", {"title": "from ui"})
        self.assertEqual(status, 201)
        self.assertEqual(set(task), {"id", "title", "done"})
        self.assertIs(task["done"], False)  # frontend checks task.done === true
        # checkbox -> PATCH {done}
        status, task, _ = self.req("PATCH", f"/api/tasks/{task['id']}", {"done": True})
        self.assertEqual((status, task["done"]), (200, True))
        # edit -> PATCH {title}
        status, task, _ = self.req("PATCH", f"/api/tasks/{task['id']}", {"title": "edited"})
        self.assertEqual((status, task["title"], task["done"]), (200, "edited", True))
        # delete -> 204 with empty body (frontend returns null on 204)
        status, body, _ = self.req("DELETE", f"/api/tasks/{task['id']}")
        self.assertEqual((status, body), (204, b""))
        self.assertEqual(self.req("GET", "/api/tasks")[1], [])

    def test_error_body_has_string_message_for_frontend(self):
        status, body, resp = self.req("POST", "/api/tasks", {"title": "  "})
        self.assertEqual(status, 400)
        self.assertIn("json", resp.getheader("Content-Type"))
        self.assertIsInstance(body["error"]["message"], str)
        self.assertTrue(body["error"]["message"])

    def test_html_in_title_is_stored_and_returned_verbatim_as_json(self):
        title = "<img src=x onerror=alert(1)>"
        _, task, resp = self.req("POST", "/api/tasks", {"title": title})
        self.assertEqual(task["title"], title)
        _, listing, resp = self.req("GET", "/api/tasks")
        self.assertEqual(listing[0]["title"], title)
        self.assertTrue(resp.getheader("Content-Type").startswith(JSON))
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")


class ApiBehaviourTests(ApiIntegrationBase):
    def test_location_header_resolves_to_created_task(self):
        _, created, resp = self.req("POST", "/api/tasks", {"title": "loc"})
        status, fetched, _ = self.req("GET", resp.getheader("Location"))
        self.assertEqual((status, fetched), (200, created))

    def test_create_with_done_true(self):
        _, task, _ = self.req("POST", "/api/tasks", {"title": "x", "done": True})
        self.assertIs(task["done"], True)

    def test_title_is_trimmed_through_api(self):
        _, task, _ = self.req("POST", "/api/tasks", {"title": "  padded  "})
        self.assertEqual(task["title"], "padded")

    def test_title_length_boundaries(self):
        ok = self.req("POST", "/api/tasks", {"title": "a" * MAX_TITLE_LENGTH})
        self.assertEqual(ok[0], 201)
        too_long = self.req("POST", "/api/tasks", {"title": "a" * (MAX_TITLE_LENGTH + 1)})
        self.assertEqual(too_long[0], 400)
        self.assertEqual(len(self.req("GET", "/api/tasks")[1]), 1)

    def test_ids_are_not_reused_after_delete(self):
        first = self.req("POST", "/api/tasks", {"title": "a"})[1]["id"]
        self.req("DELETE", f"/api/tasks/{first}")
        second = self.req("POST", "/api/tasks", {"title": "b"})[1]["id"]
        self.assertGreater(second, first)

    def test_list_is_ordered_by_id(self):
        for title in ("a", "b", "c"):
            self.req("POST", "/api/tasks", {"title": title})
        ids = [t["id"] for t in self.req("GET", "/api/tasks")[1]]
        self.assertEqual(ids, sorted(ids))

    def test_trailing_slash_on_collection(self):
        self.assertEqual(self.req("GET", "/api/tasks/")[:2], (200, []))

    def test_query_string_is_ignored(self):
        self.assertEqual(self.req("GET", "/api/tasks?x=1")[:2], (200, []))

    def test_unknown_and_huge_ids_return_404(self):
        for path in ("/api/tasks/0", "/api/tasks/99999999999999999999", "/api/tasks/-1",
                     "/api/tasks/1/extra", "/api/other", "/nope"):
            with self.subTest(path=path):
                status, body, _ = self.req("GET", path)
                self.assertEqual(status, 404)
                self.assertEqual(body["error"]["code"], 404)

    def test_put_alias_validates_like_patch(self):
        task_id = self.req("POST", "/api/tasks", {"title": "a"})[1]["id"]
        self.assertEqual(self.req("PUT", f"/api/tasks/{task_id}", {})[0], 400)
        self.assertEqual(self.req("PUT", f"/api/tasks/{task_id}", {"done": "no"})[0], 400)
        self.assertEqual(self.req("PUT", f"/api/tasks/{task_id}", {"done": True})[0], 200)

    def test_patch_with_null_or_numeric_done_is_rejected_and_state_unchanged(self):
        task_id = self.req("POST", "/api/tasks", {"title": "a"})[1]["id"]
        for bad in ({"done": None}, {"done": 1}, {"title": None}, {"title": 5}):
            with self.subTest(payload=bad):
                self.assertEqual(self.req("PATCH", f"/api/tasks/{task_id}", bad)[0], 400)
        self.assertEqual(self.req("GET", f"/api/tasks/{task_id}")[1],
                         {"id": task_id, "title": "a", "done": False})

    def test_item_405_lists_allowed_methods(self):
        _, _, resp = self.req("POST", "/api/tasks/1", {"title": "a"})
        self.assertEqual(resp.status, 405)
        self.assertEqual(resp.getheader("Allow"), "GET, PATCH, PUT, DELETE")

    def test_index_rejects_non_get(self):
        status, _, resp = self.req("POST", "/", {"title": "a"})
        self.assertEqual(status, 405)
        self.assertEqual(resp.getheader("Allow"), "GET")

    def test_charset_parameter_in_content_type_is_accepted(self):
        status, _, _ = self.req("POST", "/api/tasks", raw=b'{"title":"a"}',
                                content_type="application/json; charset=utf-8")
        self.assertEqual(status, 201)

    def test_rejected_requests_do_not_mutate_state(self):
        self.req("POST", "/api/tasks", raw=b'{"title":"a"}', content_type="text/plain")
        self.req("POST", "/api/tasks", raw=b"\xff\xfe not utf8")
        self.req("POST", "/api/tasks", raw=b"{}")
        self.assertEqual(self.req("GET", "/api/tasks")[1], [])

    def test_invalid_utf8_body_returns_400(self):
        self.assertEqual(self.req("POST", "/api/tasks", raw=b"\xff\xfe")[0], 400)

    def test_missing_content_length_returns_411(self):
        response = self.live.raw_socket(
            b"POST /api/tasks HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            b"Connection: close\r\n\r\n"
        )
        self.assertIn(b" 411 ", response.split(b"\r\n", 1)[0])

    def test_security_headers_on_api_and_error_responses(self):
        for method, path in (("GET", "/api/tasks"), ("GET", "/api/tasks/404")):
            with self.subTest(path=path):
                _, _, resp = self.req(method, path)
                self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
                self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
                self.assertEqual(resp.getheader("Cache-Control"), "no-store")

    def test_concurrent_creates_over_http_get_unique_ids(self):
        def create(i: int) -> int:
            return self.req("POST", "/api/tasks", {"title": f"t{i}"})[1]["id"]

        with ThreadPoolExecutor(max_workers=10) as pool:
            ids = list(pool.map(create, range(40)))
        self.assertEqual(len(set(ids)), 40)
        self.assertEqual(len(self.req("GET", "/api/tasks")[1]), 40)

    def test_concurrent_mixed_operations_do_not_error(self):
        task_id = self.req("POST", "/api/tasks", {"title": "shared"})[1]["id"]

        def op(i: int) -> int:
            if i % 3 == 0:
                return self.req("GET", "/api/tasks")[0]
            if i % 3 == 1:
                return self.req("PATCH", f"/api/tasks/{task_id}", {"done": i % 2 == 0})[0]
            return self.req("POST", "/api/tasks", {"title": f"n{i}"})[0]

        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses = list(pool.map(op, range(30)))
        self.assertTrue(all(s in (200, 201) for s in statuses), statuses)

    def test_deeply_nested_json_returns_400_not_500(self):
        # Suspected defect: RecursionError from json.loads is not mapped to 400.
        status, body, _ = self.req("POST", "/api/tasks", raw=b"[" * 50000)
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], 400)

    def test_oversize_body_error_is_delivered_and_server_stays_usable(self):
        big = json.dumps({"title": "x" * (200 * 1024)}).encode()
        self.assertEqual(self.req("POST", "/api/tasks", raw=big)[0], 413)
        self.assertEqual(self.req("GET", "/api/tasks")[0], 200)


class PersistenceIntegrationTests(unittest.TestCase):
    def test_data_survives_server_restart(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(os.remove, path)

        with LiveServer(path) as first:
            _, created, _ = first.request("POST", "/api/tasks", {"title": "durable", "done": True})
        with LiveServer(path) as second:
            status, listing, _ = second.request("GET", "/api/tasks")
        self.assertEqual((status, listing), (200, [created]))

    def test_delete_is_persisted(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.addCleanup(os.remove, path)

        with LiveServer(path) as first:
            task_id = first.request("POST", "/api/tasks", {"title": "gone"})[1]["id"]
            first.request("DELETE", f"/api/tasks/{task_id}")
        with LiveServer(path) as second:
            self.assertEqual(second.request("GET", "/api/tasks")[1], [])


if __name__ == "__main__":
    unittest.main()
