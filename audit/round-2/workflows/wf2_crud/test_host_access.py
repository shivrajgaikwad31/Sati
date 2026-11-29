"""Host-header allow-list (DNS rebinding defence). Run: python -m pytest -q test_host_access.py"""
from __future__ import annotations

import http.client
import json
import threading
import unittest

from api import (
    ApiError,
    LOOPBACK_HOSTS,
    build_allowed_hosts,
    check_host,
    create_server,
    parse_host_header,
)
from tasks_repo import TaskRepository


class ParseHostHeaderTests(unittest.TestCase):
    def test_parses_name_ipv4_and_bracketed_ipv6_with_or_without_port(self):
        cases = {
            "localhost": "localhost",
            "LOCALHOST:8000": "localhost",
            "127.0.0.1:65535": "127.0.0.1",
            "[::1]:8000": "::1",
            "[::1]": "::1",
            "localhost.": "localhost",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(parse_host_header(raw), expected)

    def test_rejects_missing_or_malformed_values(self):
        for raw in (None, "", "user@localhost", "localhost:abc", "local host",
                    "localhost:8000/x", "::1", "127.0.0.1:123456"):
            with self.subTest(raw=raw):
                self.assertIsNone(parse_host_header(raw))


class AllowListTests(unittest.TestCase):
    def test_loopback_bind_allows_only_loopback_names(self):
        self.assertEqual(build_allowed_hosts("127.0.0.1"), LOOPBACK_HOSTS)

    def test_wildcard_bind_is_not_added(self):
        self.assertEqual(build_allowed_hosts("0.0.0.0"), LOOPBACK_HOSTS)
        self.assertEqual(build_allowed_hosts("::"), LOOPBACK_HOSTS)

    def test_specific_bind_and_extras_are_added_lowercased(self):
        allowed = build_allowed_hosts("192.168.1.5", ["Tasks.LAN", " "])
        self.assertIn("192.168.1.5", allowed)
        self.assertIn("tasks.lan", allowed)
        self.assertNotIn("", allowed)

    def test_check_host_raises_421_for_foreign_or_missing(self):
        for raw in ("evil.example", "evil.example:8000", None, "127.0.0.1.evil.example"):
            with self.subTest(raw=raw):
                with self.assertRaises(ApiError) as ctx:
                    check_host(raw, LOOPBACK_HOSTS)
                self.assertEqual(int(ctx.exception.status), 421)

    def test_check_host_accepts_loopback(self):
        for raw in ("localhost:1", "127.0.0.1", "[::1]:8000"):
            with self.subTest(raw=raw):
                check_host(raw, LOOPBACK_HOSTS)


class HostEnforcementIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.repo = TaskRepository(":memory:")
        self.server = create_server(self.repo, "127.0.0.1", 0, log_requests=False,
                                    allowed_hosts=["tasks.local"])
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.repo.close()

    def _request(self, method, path, host, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", host)
            if body is not None:
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body)
            resp = conn.getresponse()
            return resp.status, resp.read()
        finally:
            conn.close()

    def test_rebound_host_cannot_read_write_or_delete(self):
        self.repo.create("secret")
        body = json.dumps({"title": "x"}).encode()
        attempts = [
            ("GET", "/", None),
            ("GET", "/api/tasks", None),
            ("POST", "/api/tasks", body),
            ("PATCH", "/api/tasks/1", json.dumps({"done": True}).encode()),
            ("DELETE", "/api/tasks/1", None),
        ]
        for method, path, payload in attempts:
            with self.subTest(method=method, path=path):
                status, raw = self._request(method, path, f"evil.example:{self.port}", payload)
                self.assertEqual(status, 421)
                self.assertNotIn(b"secret", raw)
                self.assertEqual(json.loads(raw)["error"]["code"], 421)
        self.assertEqual([t.title for t in self.repo.list()], ["secret"])
        self.assertFalse(self.repo.get(1).done)

    def test_configured_extra_host_is_accepted(self):
        status, _ = self._request("GET", "/api/tasks", f"tasks.local:{self.port}")
        self.assertEqual(status, 200)

    def test_loopback_hosts_accepted(self):
        for host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"[::1]:{self.port}"):
            with self.subTest(host=host):
                status, _ = self._request("GET", "/api/tasks", host)
                self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
