"""Integration tests: real HTTP server + real SQLite file, no mocks.

Run: python -m unittest -v test_integration
"""
import http.client
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path

from api import make_server
from tasks_repo import TaskRepository

INDEX_HTML = Path(__file__).with_name("index.html")


class RunningServer:
    """Context manager: starts the API on a free port over a db file."""

    def __init__(self, db_path):
        self.server = make_server(TaskRepository(db_path), port=0)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(5)


def request(conn, method, path, body=None):
    headers = {}
    data = None
    if body is not None:
        data = json.dumps(body)
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=headers)
    resp = conn.getresponse()
    raw = resp.read()
    parsed = json.loads(raw) if raw and "json" in (resp.getheader("Content-Type") or "") else None
    return resp, parsed, raw


class IntegrationTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = Path(tmp.name) / "int.db"

    def open_server(self):
        srv = RunningServer(self.db_path)
        srv.__enter__()
        self.addCleanup(srv.__exit__, None, None, None)
        return srv

    def connect(self, srv):
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        self.addCleanup(conn.close)
        return conn


class PersistenceTests(IntegrationTestCase):
    def test_data_survives_server_restart(self):
        with RunningServer(self.db_path) as srv:
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
            _, task, _ = request(conn, "POST", "/api/tasks", {"title": "persist me", "done": True})
            conn.close()
        with RunningServer(self.db_path) as srv:
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
            resp, tasks, _ = request(conn, "GET", "/api/tasks")
            conn.close()
        self.assertEqual((resp.status, tasks), (200, [task]))

    def test_ids_not_reused_after_delete_over_http(self):
        srv = self.open_server()
        conn = self.connect(srv)
        _, first, _ = request(conn, "POST", "/api/tasks", {"title": "a"})
        request(conn, "DELETE", f"/api/tasks/{first['id']}")
        _, second, _ = request(conn, "POST", "/api/tasks", {"title": "b"})
        self.assertGreater(second["id"], first["id"])

    def test_unicode_title_round_trips(self):
        srv = self.open_server()
        conn = self.connect(srv)
        title = "買い物 🛒 <b>&amp;</b>"
        _, created, _ = request(conn, "POST", "/api/tasks", {"title": title})
        _, fetched, _ = request(conn, "GET", f"/api/tasks/{created['id']}")
        self.assertEqual(fetched["title"], title)


class ConnectionTests(IntegrationTestCase):
    def test_keep_alive_connection_serves_whole_crud_sequence(self):
        srv = self.open_server()
        conn = self.connect(srv)  # one socket for every call below
        resp, task, _ = request(conn, "POST", "/api/tasks", {"title": "x"})
        self.assertEqual(resp.status, 201)
        url = f"/api/tasks/{task['id']}"
        self.assertEqual(request(conn, "PATCH", url, {"done": True})[0].status, 200)
        resp, _, raw = request(conn, "DELETE", url)  # 204 must not corrupt framing
        self.assertEqual((resp.status, raw), (204, b""))
        resp, tasks, _ = request(conn, "GET", "/api/tasks")
        self.assertEqual((resp.status, tasks), (200, []))

    def test_connection_stays_usable_after_client_error(self):
        srv = self.open_server()
        conn = self.connect(srv)
        conn.request("POST", "/api/tasks", body="{bad", headers={"Content-Type": "application/json"})
        bad = conn.getresponse()
        bad.read()
        self.assertEqual(bad.status, 400)
        resp, tasks, _ = request(conn, "GET", "/api/tasks")
        self.assertEqual((resp.status, tasks), (200, []))

    def test_two_servers_on_separate_databases_are_isolated(self):
        other_db = self.db_path.with_name("other.db")
        with RunningServer(self.db_path) as a, RunningServer(other_db) as b:
            ca = http.client.HTTPConnection("127.0.0.1", a.port, timeout=5)
            cb = http.client.HTTPConnection("127.0.0.1", b.port, timeout=5)
            request(ca, "POST", "/api/tasks", {"title": "only in a"})
            _, in_b, _ = request(cb, "GET", "/api/tasks")
            ca.close()
            cb.close()
        self.assertEqual(in_b, [])


class ConcurrencyTests(IntegrationTestCase):
    def test_mixed_concurrent_writes_leave_consistent_state(self):
        srv = self.open_server()
        setup = self.connect(srv)
        ids = [request(setup, "POST", "/api/tasks", {"title": f"s{n}"})[1]["id"] for n in range(5)]
        statuses, lock = [], threading.Lock()

        def worker(kind, arg):
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
            try:
                if kind == "create":
                    status = request(conn, "POST", "/api/tasks", {"title": f"c{arg}"})[0].status
                elif kind == "patch":
                    status = request(conn, "PATCH", f"/api/tasks/{arg}", {"done": True})[0].status
                else:
                    status = request(conn, "DELETE", f"/api/tasks/{arg}")[0].status
            finally:
                conn.close()
            with lock:
                statuses.append((kind, status))

        jobs = [("create", n) for n in range(10)] + [("patch", i) for i in ids[:3]] \
            + [("delete", i) for i in ids[3:]]
        threads = [threading.Thread(target=worker, args=j) for j in jobs]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)

        expected = {"create": 201, "patch": 200, "delete": 204}
        self.assertEqual(len(statuses), len(jobs))
        for kind, status in statuses:
            self.assertEqual(status, expected[kind], kind)
        _, tasks, _ = request(setup, "GET", "/api/tasks")
        self.assertEqual(len(tasks), 5 - 2 + 10)
        self.assertTrue(all(t["done"] for t in tasks if t["id"] in ids[:3]))


class FrontendContractTests(IntegrationTestCase):
    """index.html must call only endpoints/methods the server actually supports."""

    def test_served_page_matches_file_on_disk(self):
        srv = self.open_server()
        conn = self.connect(srv)
        resp, _, raw = request(conn, "GET", "/")
        self.assertEqual(raw, INDEX_HTML.read_bytes())
        self.assertIn("text/html", resp.getheader("Content-Type"))

    def test_every_method_used_by_page_is_accepted_by_item_route(self):
        page = INDEX_HTML.read_text(encoding="utf-8")
        used = set(re.findall(r'method:\s*"([A-Z]+)"', page))
        self.assertTrue(used, "no fetch methods found in index.html")
        srv = self.open_server()
        conn = self.connect(srv)
        _, task, _ = request(conn, "POST", "/api/tasks", {"title": "t"})
        for method in sorted(used - {"DELETE"}):
            body = {"POST": {"title": "n"}}.get(method, {"done": True})
            path = "/api/tasks" if method == "POST" else f"/api/tasks/{task['id']}"
            with self.subTest(method=method):
                self.assertNotEqual(request(conn, method, path, body)[0].status, 405)
        self.assertEqual(request(conn, "DELETE", f"/api/tasks/{task['id']}")[0].status, 204)

    def test_list_response_is_bare_array_the_page_can_render(self):
        srv = self.open_server()
        conn = self.connect(srv)
        request(conn, "POST", "/api/tasks", {"title": "t"})
        _, tasks, _ = request(conn, "GET", "/api/tasks")
        self.assertIsInstance(tasks, list)
        self.assertEqual(set(tasks[0]), {"id", "title", "done"})


class UnsupportedMethodTests(IntegrationTestCase):
    # Defect probe (not in contract): HEAD/OPTIONS fall through to
    # BaseHTTPRequestHandler, which replies 501 with an HTML body instead of
    # the JSON error shape. Marked expectedFailure until production is fixed.
    @unittest.expectedFailure
    def test_options_returns_json_error_not_html(self):
        srv = self.open_server()
        conn = self.connect(srv)
        resp, body, _ = request(conn, "OPTIONS", "/api/tasks")
        self.assertIn(resp.status, (204, 405))
        if resp.status == 405:
            self.assertEqual(body["error"]["code"], "method_not_allowed")


if __name__ == "__main__":
    unittest.main()
