"""JSON API contracts for GUI discovery and build previews."""

# pylint: disable=missing-function-docstring,duplicate-code

from http.client import HTTPConnection
import json
import threading
import unittest
from unittest.mock import patch

from dcdocker import service
from dcdocker.gui import server


class GuiApiTests(unittest.TestCase):
    """Exercise protected discovery and preview endpoints."""
    def setUp(self):
        self.gui = server.create_server(token="api-token")
        self.thread = threading.Thread(target=self.gui.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.gui.shutdown()
        self.thread.join(timeout=2)
        self.gui.server_close()

    def request(self, method, path, payload=None, token=True):
        connection = HTTPConnection("127.0.0.1", self.gui.server_address[1], timeout=2)
        headers = {}
        body = None
        if token:
            headers["X-DCDocker-Token"] = "api-token"
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response, json.loads(data)

    def test_plan_endpoint_delegates_to_service(self):
        expected = {
            "build_type": "dc-chain",
            "spec": {"namespace": "test"},
            "plan": {"image": "test/dc-chain:16.2.0", "command": ["docker", "build"],
                     "display_command": "docker build"},
        }
        with patch("dcdocker.gui.routes.service.plan_build", return_value=expected) as plan:
            response, data = self.request(
                "POST", "/api/plan", {"build_type": "dc-chain", "namespace": "test"}
            )
        self.assertEqual(response.status, 200)
        self.assertEqual(data, expected)
        plan.assert_called_once_with({"build_type": "dc-chain", "namespace": "test"})

    def test_invalid_plan_is_a_client_error(self):
        with patch("dcdocker.gui.routes.service.plan_build",
                   side_effect=service.ServiceInputError("bad input")):
            response, data = self.request("POST", "/api/plan", {})
        self.assertEqual(response.status, 400)
        self.assertEqual(data, {"error": "bad input"})

    def test_profile_discovery_forwards_query(self):
        with patch("dcdocker.gui.routes.service.discover_profiles",
                   return_value=[{"name": "16.2.0"}]) as discover:
            response, data = self.request("GET", "/api/profiles?refresh=true")
        self.assertEqual(response.status, 200)
        self.assertEqual(data, [{"name": "16.2.0"}])
        discover.assert_called_once_with(kos_path=None, kos_ref=None, refresh=True)

    def test_snapshot_discovery_preserves_source_and_year(self):
        with patch("dcdocker.gui.routes.service.discover_snapshots",
                   return_value=[{"source": "kos", "kind": "tag", "ref": "01MAR25"}]) as discover:
            response, data = self.request("GET", "/api/snapshots/kos?year=2025")
        self.assertEqual(response.status, 200)
        self.assertEqual(data, [{"source": "kos", "kind": "tag", "ref": "01MAR25"}])
        discover.assert_called_once_with("kos", year=2025, refresh=False)

    def test_invalid_query_and_missing_token_are_rejected(self):
        response, data = self.request("GET", "/api/snapshots/kos?year=bad")
        self.assertEqual(response.status, 400)
        self.assertIn("integer", data["error"])

        response, data = self.request("GET", "/api/plan", token=False)
        self.assertEqual(response.status, 403)
        self.assertIn("token", data["error"])


if __name__ == "__main__":
    unittest.main()
