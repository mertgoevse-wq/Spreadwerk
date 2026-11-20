import json
import threading
import time
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

import app as app_module
import provider_registry
import respan_bridge
from providers import ProviderConfig, chat_completion

REVIEW = {"verdict": "KEEP_PAPER", "summary": "Fixture-Prüfung: Walk-Forward hält nach Stresskosten.",
          "actions": ["Prüffenster beibehalten"]}


class FixtureProvider(BaseHTTPRequestHandler):
    """A local OpenAI-compatible stand-in so no provider key is needed."""

    requests = []
    content = "KEEP_PAPER"

    def do_GET(self):
        self._send({"object": "list", "data": [{"id": "fixture-chat", "object": "model"}]})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        type(self).requests.append(json.loads(self.rfile.read(length)))
        self._send({
            "id": "chatcmpl-fixture",
            "object": "chat.completion",
            "created": 0,
            "model": "fixture-chat",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": type(self).content}}],
        })

    def _send(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class PresetTests(unittest.TestCase):
    def test_preset_is_a_local_gateway_without_own_key(self):
        preset = provider_registry.PRESETS["respan"]
        self.assertFalse(preset.key_required)
        self.assertEqual(preset.base_url, respan_bridge.base_url())
        self.assertEqual(preset.protocol, "openai")
        self.assertIn("respan", provider_registry._TRAINER_PRESETS)


class StartTests(unittest.TestCase):
    def test_disabled_or_invalid_configuration_disables_the_listener(self):
        self.assertIsNone(respan_bridge.start({"respan": {"enabled": False}}))
        self.assertIsNone(respan_bridge.start({"respan": {"port": 80}}))
        self.assertIsNone(respan_bridge.start({"openclaw": {"bridge": True}}))


class ReasonTests(unittest.TestCase):
    def test_configuration_problems_are_named(self):
        self.assertIn("deaktiviert", respan_bridge.unavailable_reason({"respan": {"enabled": False}}))
        self.assertIn("Port", respan_bridge.unavailable_reason({"respan": {"port": 80}}))
        with TemporaryDirectory() as directory:
            missing = Path(directory) / "gateway.toml"
            self.assertIn("Konfiguration fehlt",
                          respan_bridge.unavailable_reason({"respan": {"config": str(missing)}}))

    def test_a_configured_gateway_has_no_reason(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "gateway.toml"
            path.write_text('[providers.fixture]\nformats = ["openai-chat"]\n'
                            'base_url = "http://127.0.0.1:9/v1"\n', encoding="utf-8")
            self.assertIsNone(respan_bridge.unavailable_reason({"respan": {"config": str(path)}}))

    def test_dashboard_names_the_reason_without_a_gateway(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        application = app_module.Application(Path(directory.name), {"respan": {"enabled": False}},
                                             running=False)
        self.addCleanup(application.autopilot.stop_worker)
        server = app_module.Server(("127.0.0.1", 0), app_module.Handler)
        server.application = application
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05},
                                  daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        self.addCleanup(connection.close)
        connection.request("GET", "/api/providers",
                           headers={"Host": f"127.0.0.1:{server.server_port}"})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        gateway = json.loads(response.read())["gateway"]
        self.assertFalse(gateway["running"])
        self.assertIn("deaktiviert", gateway["reason"])


class GatewayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.provider = ThreadingHTTPServer(("127.0.0.1", 0), FixtureProvider)
        cls.provider_thread = threading.Thread(target=cls.provider.serve_forever, daemon=True)
        cls.provider_thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.provider.shutdown()
        cls.provider.server_close()
        cls.provider_thread.join()

    def setUp(self):
        FixtureProvider.requests.clear()
        FixtureProvider.content = "KEEP_PAPER"
        self.addCleanup(setattr, FixtureProvider, "content", "KEEP_PAPER")
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.toml = self.path / "gateway.toml"
        self.toml.write_text(
            "[providers.fixture]\n"
            'formats = ["openai-chat"]\n'
            f'base_url = "http://127.0.0.1:{self.provider.server_port}/v1"\n'
            "\n"
            '[routes."spreadwerk-trainer"]\n'
            'to = "fixture/fixture-chat"\n',
            encoding="utf-8",
        )
        self.port = self._free_port()

    @staticmethod
    def _free_port():
        probe = ThreadingHTTPServer(("127.0.0.1", 0), FixtureProvider)
        port = probe.server_port
        probe.server_close()
        return port

    def _start_bridge(self):
        bridge = respan_bridge.start({"respan": {"port": self.port, "config": str(self.toml)}})
        self.assertIsNotNone(bridge)
        self.addCleanup(bridge.stop)
        return bridge

    def _request(self, connection, method, path, body=None):
        headers = {"Host": self.host}
        payload = None
        if body is not None:
            payload = json.dumps(body)
            headers["Content-Type"] = "application/json"
            headers["X-Bot-Request"] = "1"
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read())

    def test_project_provider_path_is_routed_by_the_gateway(self):
        bridge = self._start_bridge()
        self.assertEqual(bridge.base_url, f"http://127.0.0.1:{self.port}/v1")
        self.assertIn("fixture-chat", bridge.models())
        answer = chat_completion(
            ProviderConfig(bridge.base_url, "spreadwerk-trainer", timeout=30, preset="respan"),
            [{"role": "system", "content": "Antworte kurz."},
             {"role": "user", "content": "Bewerte den Trainingslauf."}],
            max_tokens=64,
        )
        self.assertEqual(answer, "KEEP_PAPER")
        self.assertEqual(FixtureProvider.requests[0]["model"], "fixture-chat")

    def test_dashboard_coach_reaches_the_gateway(self):
        FixtureProvider.content = json.dumps(REVIEW, ensure_ascii=False)
        bridge = self._start_bridge()
        application = app_module.Application(self.path, {}, running=False)
        self.addCleanup(application.autopilot.stop_worker)
        application.gateway = bridge
        server = app_module.Server(("127.0.0.1", 0), app_module.Handler)
        server.application = application
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05},
                                  daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        self.host = f"127.0.0.1:{server.server_port}"
        self.addCleanup(connection.close)

        status, providers = self._request(connection, "GET", "/api/providers")
        self.assertEqual(status, 200)
        self.assertTrue(providers["gateway"]["running"])
        self.assertEqual(providers["gateway"]["base_url"], bridge.base_url)

        status, _ = self._request(connection, "POST", "/api/providers/save", {
            "preset": "respan", "base_url": bridge.base_url,
            "model": "spreadwerk-trainer", "role": "trainer",
        })
        self.assertEqual(status, 200)
        status, _ = self._request(connection, "POST", "/api/strategy/coach", {})
        self.assertIn(status, (200, 202))
        deadline = time.monotonic() + 15
        review = {}
        while time.monotonic() < deadline:
            _, state = self._request(connection, "GET", "/api/state")
            review = state["ai"]["trainer_review"] or {}
            if review.get("status") != "running":
                break
            time.sleep(0.1)
        self.assertEqual(review.get("status"), "complete", review)
        self.assertEqual(review.get("verdict"), "KEEP_PAPER")
        self.assertEqual(review.get("provider"), "Respan Gateway (lokal)")