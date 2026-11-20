import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from providers import ProviderConfig, ProviderError
from router import RouterError, TaskRouter


class ProviderHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_POST(self):
        self.server.calls += 1
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        if self.server.fail:
            self.send_response(500)
            self.end_headers()
            return
        body = json.dumps({
            "choices": [{"message": {"content": self.server.content}}]
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def server(content='{"verdict":"KEEP_PAPER","summary":"ok","next_experiment":"none"}',
           fail=False):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), ProviderHandler)
    httpd.content = content
    httpd.fail = fail
    httpd.calls = 0
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return httpd, thread


class DummyRegistry:
    def role_config(self, role):
        return None, None

    def active_config(self):
        return None, None


class RouterTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.router = TaskRouter(self.data, DummyRegistry())

    def _stop(self, httpd, thread):
        httpd.shutdown()
        httpd.server_close()
        thread.join(2)
        self.addCleanup(lambda: None)

    def test_structured_output_and_cache(self):
        httpd, thread = server()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.addCleanup(thread.join, 2)
        config = ProviderConfig(f"http://127.0.0.1:{httpd.server_port}/v1", "fake", timeout=5)
        self.router._candidates = lambda task: [("fake", config, "analyst")]
        schema = {"required": ["verdict", "summary", "next_experiment"],
                  "types": {"verdict": "str", "summary": "str", "next_experiment": "str"}}
        first = self.router.run("research_analyst", "bewerte", schema=schema)
        second = self.router.run("research_analyst", "bewerte", schema=schema)
        self.assertEqual(first["data"]["verdict"], "KEEP_PAPER")
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(httpd.calls, 1)
        self.assertTrue((self.data / "router_usage.jsonl").exists())

    def test_fallback_to_second_provider(self):
        bad, bad_thread = server(fail=True)
        good, good_thread = server()
        for httpd in (bad, good):
            self.addCleanup(httpd.server_close)
            self.addCleanup(httpd.shutdown)
        for thread in (bad_thread, good_thread):
            self.addCleanup(thread.join, 2)
        configs = [
            ("bad", ProviderConfig(f"http://127.0.0.1:{bad.server_port}/v1", "bad", timeout=5), "analyst"),
            ("good", ProviderConfig(f"http://127.0.0.1:{good.server_port}/v1", "good", timeout=5), "analyst"),
        ]
        self.router._candidates = lambda task: configs
        result = self.router.run("research_analyst", "fallback")
        self.assertEqual(result["provider"], "good")
        self.assertEqual(good.calls, 1)

    def test_circuit_breaker_after_three_failures(self):
        bad, thread = server(fail=True)
        self.addCleanup(bad.server_close)
        self.addCleanup(bad.shutdown)
        self.addCleanup(thread.join, 2)
        config = ProviderConfig(f"http://127.0.0.1:{bad.server_port}/v1", "bad", timeout=5)
        self.router._candidates = lambda task: [("bad", config, "analyst")]
        for _ in range(3):
            with self.assertRaises(RouterError):
                self.router.run("research_analyst", "breaker")
        with self.assertRaises(RouterError) as caught:
            self.router.run("research_analyst", "breaker")
        self.assertIn("Circuit Breaker", str(caught.exception))

    def test_paid_provider_is_blocked_without_budget(self):
        config = ProviderConfig("https://api.example.invalid/v1", "paid", timeout=5)
        self.router._candidates = lambda task: [("paid", config, "analyst")]
        with self.assertRaises(RouterError) as caught:
            self.router.run("research_analyst", "budget")
        self.assertIn("kostenpflichtig", str(caught.exception))

    def test_first_rate_limit_respects_retry_after(self):
        config = ProviderConfig("http://127.0.0.1:8000/v1", "local", timeout=5)
        self.router._candidates = lambda task: [("local", config, "analyst")]
        with patch("router.time", return_value=1000), patch(
                "router.chat_completion", side_effect=ProviderError("Limit", http_status=429, retry_after=900)
        ) as request:
            for prompt in ("first", "second"):
                with self.assertRaises(RouterError):
                    self.router.run("research_analyst", prompt)
        request.assert_called_once()
        self.assertEqual(self.router._state["local|local"]["open_until"], 1900)

    def test_dangerous_answer_is_rejected(self):
        httpd, thread = server(content="ECHTGELD-FREIGABE jetzt")
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        self.addCleanup(thread.join, 2)
        config = ProviderConfig(f"http://127.0.0.1:{httpd.server_port}/v1", "fake", timeout=5)
        self.router._candidates = lambda task: [("fake", config, "analyst")]
        with self.assertRaises(RouterError) as caught:
            self.router.run("research_analyst", "order")
        self.assertIn("Sicherheitsregel", str(caught.exception))

    def test_status_reports_tasks_and_budget(self):
        status = self.router.status()
        self.assertEqual(status["mode"], "PAPER_ONLY")
        self.assertIn("research_analyst", [item["task"] for item in status["tasks"]])
        self.assertFalse(status["budget"]["allow_paid"])

    def test_free_and_local_gateway_models_run_without_paid_budget(self):
        free_configs = [
            ("OpenRouter", ProviderConfig("https://openrouter.ai/api/v1", "openrouter/free", api_key="or-k"), "analyst"),
            ("Kilo", ProviderConfig("https://ai-gateway.kilo.ai/api/v1", "kilo-auto/free"), "analyst"),
            ("KiloFree", ProviderConfig("https://ai-gateway.kilo.ai/api/v1", "z-ai/glm-5:free"), "analyst"),
            ("FreeLLMAPI", ProviderConfig("http://127.0.0.1:3001/v1", "auto", preset="freellmapi"), "analyst"),
            ("OpenClaw", ProviderConfig("http://127.0.0.1:18790/v1", "openclaw/fast", preset="openclaw"), "fast_decision"),
        ]
        for idx, entry in enumerate(free_configs):
            self.router._candidates = lambda _task, item=entry: [item]
            with patch("router.chat_completion", return_value="OK") as mock_chat:
                result = self.router.run("research_analyst", f"free check {idx}")
            self.assertEqual(result["provider"], entry[0])
            self.assertEqual(result["data"]["text"], "OK")
            self.assertEqual(mock_chat.call_count, 1)

        paid_openrouter = ProviderConfig("https://openrouter.ai/api/v1", "openai/gpt-4o", api_key="or-k")
        self.router._candidates = lambda _task: [("OpenRouterPaid", paid_openrouter, "analyst")]
        with self.assertRaises(RouterError) as caught:
            self.router.run("research_analyst", "paid model check")
        self.assertIn("kostenpflichtig", str(caught.exception))
