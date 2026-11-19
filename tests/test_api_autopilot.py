import json
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory

import app as app_module


class AutopilotApiTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data_dir = Path(folder.name)
        self.application = app_module.Application(self.data_dir, {}, running=False)
        self.server = app_module.Server(("127.0.0.1", 0), app_module.Handler)
        self.server.application = self.application
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port
        self.host = f"127.0.0.1:{self.port}"
        self.addCleanup(self.application.stop_worker if hasattr(self.application, "stop_worker") else lambda: None)
        self.addCleanup(self.application.autopilot.stop_worker)

    def _request(self, method, path, body=None, headers=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            hdrs = {"Host": self.host}
            payload = None
            if body is not None:
                payload = json.dumps(body)
                hdrs["Content-Type"] = "application/json"
                hdrs["X-Bot-Request"] = "1"
            if headers:
                hdrs.update(headers)
            connection.request(method, path, body=payload, headers=hdrs)
            response = connection.getresponse()
            raw = response.read()
            return response.status, dict(response.getheaders()), raw
        finally:
            connection.close()

    def test_state_exposes_autopilot_universe_and_lifecycle(self):
        status, _, raw = self._request("GET", "/api/state")
        self.assertEqual(status, 200)
        state = json.loads(raw)
        self.assertIn("autopilot", state)
        self.assertIn("universe", state)
        self.assertIn("champions", state)
        self.assertIn("lifecycle", state)
        self.assertFalse(state["autopilot"]["enabled"])
        self.assertEqual(state["mode"], "PAPER_ONLY")

    def test_read_endpoints_and_icon(self):
        for path in ("/api/autopilot", "/api/universe", "/api/champions",
                     "/api/lifecycle", "/api/router"):
            status, _, raw = self._request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIsInstance(json.loads(raw), dict)
        status, headers, raw = self._request("GET", "/icon.ico")
        self.assertEqual(status, 200)
        self.assertIn("image/x-icon", headers.get("Content-Type", ""))
        self.assertTrue(raw.startswith(b"\x00\x00\x01\x00"))
        status, _, raw = self._request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Training starten", raw)
        self.assertIn(b"SPREADWERK", raw)

    def test_invalid_actions_are_rejected(self):
        status, _, raw = self._request("POST", "/api/autopilot", {"action": "bogus"})
        self.assertEqual(status, 400)
        self.assertIn("Unbekannte", json.loads(raw)["message"])
        status, _, raw = self._request("POST", "/api/autopilot", {"action": "start", "scope": "unknown"})
        self.assertEqual(status, 400)
        status, _, raw = self._request("POST", "/api/router", {"task": "bogus", "prompt": "x"})
        self.assertEqual(status, 400)
        status, _, raw = self._request("POST", "/api/lifecycle", {"action": "bogus"})
        self.assertEqual(status, 400)

    def test_stop_without_cycle_is_safe(self):
        status, _, raw = self._request("POST", "/api/autopilot", {"action": "stop"})
        self.assertEqual(status, 202)
        payload = json.loads(raw)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["autopilot"]["enabled"])

    def test_swarm_routes_are_local_and_active_archive_keeps_its_own_job(self):
        self.application.research.update(status="running", progress={"percent": 23})
        status, _, raw = self._request("GET", "/api/swarm")
        self.assertEqual((status, json.loads(raw)["status"]), (200, "IDLE"))
        start = {"action": "start", "candidate_budget": 5, "symbols": ["BTCEUR"]}
        status, _, _ = self._request("POST", "/api/swarm", start, {"Origin": "https://example.org"})
        self.assertEqual(status, 403)
        status, _, raw = self._request("POST", "/api/swarm", start)
        self.assertEqual(status, 202)
        run_id = json.loads(raw)["run_id"]
        status, _, raw = self._request("GET", f"/api/swarm?run={run_id}")
        self.assertEqual((status, json.loads(raw)["status"]), (200, "QUEUED"))
        status, _, duplicate = self._request("POST", "/api/swarm", start)
        self.assertEqual((status, json.loads(duplicate)["run_id"]), (202, run_id))
        status, _, _ = self._request("POST", "/api/swarm", {"action": "start"})
        self.assertEqual(status, 409)
        status, _, _ = self._request("POST", "/api/swarm", {"action": "cancel"})
        self.assertEqual(status, 202)
        self.assertEqual(self.application.autopilot.swarm.snapshot()["status"], "CANCELLED")
        self.assertEqual(self.application.research["status"], "running")
        self.assertFalse(self.application.research_cancel.is_set())

    def test_mcp_http_lists_swarm_tools_and_terminates_notification(self):
        status, _, raw = self._request("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(status, 200)
        tools = json.loads(raw)["result"]["tools"]
        self.assertIn("swarm_status", {tool["name"] for tool in tools})
        self.assertIn("start_strategy_swarm", {tool["name"] for tool in tools})
        status, _, raw = self._request("POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual((status, raw), (202, b""))

    def test_full_training_queues_without_restarting_the_archive(self):
        self.application.research.update(status="running", progress={"percent": 50})
        status, _, raw = self._request("POST", "/api/strategy", {"scope": "full_history"})
        self.assertEqual(status, 202, raw)
        cycle = self.application.autopilot.queue.latest_cycle()
        self.assertEqual(cycle["scope"], "full_history")
        kinds = {item["kind"] for item in self.application.autopilot.queue.jobs(cycle["id"])}
        self.assertIn("train", kinds)
        self.assertNotIn("research", kinds)
        self.assertNotIn("ai_review", kinds)
        self.assertFalse(self.application.research_cancel.is_set())
