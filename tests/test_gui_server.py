"""Loopback GUI server and static-shell contracts."""

# pylint: disable=missing-function-docstring

from http.client import HTTPConnection
import json
import threading
import unittest

from dcdocker.gui import server


class GuiServerTests(unittest.TestCase):
    """Serve only the local shell and protected health endpoint."""
    def setUp(self):
        self.gui = server.create_server(token="test-token")
        self.thread = threading.Thread(target=self.gui.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.gui.shutdown()
        self.thread.join(timeout=2)
        self.gui.server_close()

    def request(self, method, path, headers=None):
        connection = HTTPConnection("127.0.0.1", self.gui.server_address[1], timeout=2)
        connection.request(method, path, headers=headers or {})
        response = connection.getresponse()
        body = response.read()
        connection.close()
        return response, body

    def test_root_serves_static_shell_without_api_access(self):
        response, body = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        self.assertIn("text/html", response.getheader("Content-Type"))
        self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
        self.assertIn("default-src 'self'", response.getheader("Content-Security-Policy"))
        self.assertIn(b"dcdocker", body)

    def test_static_assets_are_served_from_package(self):
        for asset, content_type in (("app.js", "text/javascript"),
                                     ("style.css", "text/css")):
            with self.subTest(asset=asset):
                response, body = self.request("GET", f"/static/{asset}")
                self.assertEqual(response.status, 200)
                self.assertIn(content_type, response.getheader("Content-Type"))
                self.assertTrue(body)

    def test_health_requires_capability_token(self):
        response, body = self.request("GET", "/api/health")
        self.assertEqual(response.status, 403)
        self.assertEqual(json.loads(body)["error"], "invalid GUI token")

        response, body = self.request(
            "GET", "/api/health", {"X-DCDocker-Token": "test-token"}
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(body)["status"], "ok")

    def test_non_ascii_token_is_rejected_without_error(self):
        response, body = self.request("GET", "/api/health", {"X-DCDocker-Token": "\u00e9"})
        self.assertEqual(response.status, 403)
        self.assertEqual(json.loads(body)["error"], "invalid GUI token")

    def test_job_log_offset_must_be_non_negative_integer(self):
        for query in ("since=-1", "since=abc"):
            with self.subTest(query=query):
                response, body = self.request(
                    "GET", "/api/jobs/missing?" + query, {"X-DCDocker-Token": "test-token"})
                self.assertEqual(response.status, 400)
                self.assertIn("since", json.loads(body)["error"])

    def test_unknown_and_mutating_routes_are_not_available(self):
        for method, path in (("GET", "/missing"), ("POST", "/api/build")):
            with self.subTest(method=method):
                response, _ = self.request(method, path, {"X-DCDocker-Token": "test-token"})
                self.assertEqual(response.status, 404)

    def test_server_rejects_non_loopback_host(self):
        with self.assertRaises(ValueError):
            server.create_server(host="0.0.0.0")


class GuiServerIpv6Tests(unittest.TestCase):
    """The advertised ::1 loopback host binds and prints a valid URL."""
    def test_ipv6_loopback_url_is_bracketed(self):
        try:
            gui = server.create_server(host="::1", token="test-token")
        except OSError as error:
            self.skipTest(f"IPv6 loopback unavailable: {error}")
        self.addCleanup(gui.server_close)
        self.assertTrue(gui.url.startswith("http://[::1]:"))


if __name__ == "__main__":
    unittest.main()
