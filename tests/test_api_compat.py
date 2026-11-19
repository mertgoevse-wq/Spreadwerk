import json
import sys
import threading
import unittest
from contextlib import nullcontext
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import app as app_module
import desktop as desktop_module


class LoopbackApiCompatTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data_dir = Path(folder.name)
        self.application = app_module.Application(self.data_dir, {}, running=False)
        self.server = app_module.Server(("127.0.0.1", 0), app_module.Handler)
        self.server.application = self.application
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port
        self.host = f"127.0.0.1:{self.port}"

    def _request(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            hdrs = {"Host": self.host}
            payload = None
            if body is not None:
                payload = body if isinstance(body, (bytes, str)) else json.dumps(body)
                hdrs["Content-Type"] = "application/json"
            if headers:
                hdrs.update(headers)
            conn.request(method, path, body=payload, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            parsed = json.loads(raw) if raw else None
            return resp.status, dict(resp.getheaders()), parsed
        finally:
            conn.close()

    def test_v1_models_and_manifest_enforce_loopback_host(self):
        status, _, payload = self._request("GET", "/v1/models")
        self.assertEqual(status, 200)
        self.assertEqual(payload["object"], "list")
        self.assertEqual(
            [item["id"] for item in payload["data"]],
            ["spreadwerk-operator", "spreadwerk-ml-lab", "spreadwerk-arbitrage"],
        )

        bad_status, _, _ = self._request("GET", "/v1/models", headers={"Host": f"evil.example:{self.port}"})
        self.assertEqual(bad_status, 403)

        manifest_status, manifest_headers, manifest = self._request("GET", "/manifest.webmanifest")
        self.assertEqual(manifest_status, 200)
        self.assertIn("application/manifest+json", manifest_headers.get("Content-Type", ""))
        self.assertEqual(manifest["short_name"], "Spreadwerk")

    def test_openai_chat_completions_security_status_and_paper_only_invariant(self):
        # Save a provider profile with a secret key to verify it is never leaked via /v1/chat/completions.
        secret = "sk-super-secret-do-not-leak-12345"
        self.application.providers.save({
            "preset": "custom",
            "base_url": f"http://{self.host}/v1",
            "model": "spreadwerk-operator",
            "api_key": secret,
        })

        # Host / Origin / Content-Type enforcement
        self.assertEqual(
            self._request("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "Status"}]},
                          headers={"Host": "evil.example"})[0],
            403,
        )
        self.assertEqual(
            self._request("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "Status"}]},
                          headers={"Origin": "https://evil.example"})[0],
            403,
        )
        self.assertEqual(
            self._request("POST", "/v1/chat/completions", '{"messages":[{"role":"user","content":"Status"}]}',
                          headers={"Content-Type": "text/plain"})[0],
            403,
        )

        # Standard OpenAI HTTP client without X-Bot-Request or Origin succeeds for status inspection.
        status, _, body = self._request("POST", "/v1/chat/completions", {
            "model": "spreadwerk-operator",
            "messages": [{"role": "user", "content": "Bitte gib mir den aktuellen Paper-Status."}],
        })
        self.assertEqual(status, 200)
        self.assertEqual(body["object"], "chat.completion")
        self.assertEqual(body["model"], "spreadwerk-operator")
        self.assertEqual(body["choices"][0]["finish_reason"], "stop")
        content = body["choices"][0]["message"]["content"]
        self.assertIn("PAPER_ONLY", content)
        self.assertNotIn(secret, content)
        self.assertIn("max_drawdown_pct", content)
        self.assertIn("blocked_by_cost_count", content)
        self.assertIn("cycle_hurdle_bps", content)

        # Same-origin browser request without X-Bot-Request may inspect status, but cannot trigger commands.
        ro_status, _, _ = self._request("POST", "/v1/chat/completions", {
            "messages": [{"role": "user", "content": "Status?"}],
        }, headers={"Origin": f"http://{self.host}"})
        self.assertEqual(ro_status, 200)

        denied_status, _, denied = self._request("POST", "/v1/chat/completions", {
            "messages": [{"role": "user", "content": '{"command": "start_paper"}'}],
        }, headers={"Origin": f"http://{self.host}"})
        self.assertEqual(denied_status, 403)
        self.assertEqual(denied["error"]["type"], "permission_error")
        self.assertFalse(self.application.running)

    def test_openai_and_anthropic_paper_commands_and_strategy_api(self):
        # Start paper trading via OpenAI endpoint
        status, _, started = self._request("POST", "/v1/chat/completions", {
            "model": "spreadwerk-arbitrage",
            "messages": [{"role": "user", "content": 'Bitte ausführen: {"command": "start_paper"}'}],
        })
        self.assertEqual(status, 200)
        self.assertTrue(self.application.running)
        self.assertIn('"accepted": true', started["choices"][0]["message"]["content"])
        self.assertIn('"mode": "PAPER_ONLY"', started["choices"][0]["message"]["content"])

        # Pause paper trading via Anthropic /v1/messages with system prompt and content blocks
        anth_status, _, paused = self._request("POST", "/v1/messages", {
            "model": "spreadwerk-operator",
            "max_tokens": 256,
            "system": "Antworte knapp auf Deutsch.",
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": '{"command": "pause_paper"}'}]},
            ],
        })
        self.assertEqual(anth_status, 200)
        self.assertEqual(paused["type"], "message")
        self.assertEqual(paused["role"], "assistant")
        self.assertEqual(paused["stop_reason"], "end_turn")
        self.assertFalse(self.application.running)
        text = paused["content"][0]["text"]
        self.assertIn("PAPER_ONLY", text)
        self.assertIn('"command": "pause_paper"', text)
        self.assertIn('"accepted": true', text)

        # Unsupported live-order command is rejected cleanly while preserving PAPER_ONLY
        rej_status, _, rejected = self._request("POST", "/v1/messages", {
            "model": "spreadwerk-operator",
            "messages": [{"role": "user", "content": '{"command": "execute_live_order"}'}],
        })
        self.assertEqual(rej_status, 200)
        self.assertIn('"accepted": false', rejected["content"][0]["text"])
        self.assertFalse(self.application.running)

        # Trigger train_models through /v1/chat/completions and verify scope + all_models forwarding
        with patch.object(self.application.models, "request_history", return_value=True) as mock_train:
            tr_status, _, tr_resp = self._request("POST", "/v1/chat/completions", {
                "model": "spreadwerk-ml-lab",
                "messages": [{"role": "user", "content": '{"command": "train_models", "scope": "core", "all_models": false}'}],
            })
        self.assertEqual(tr_status, 200)
        mock_train.assert_called_once_with(scope="core", all_models=False, live_quotes=[])
        self.assertIn('"accepted": true', tr_resp["choices"][0]["message"]["content"])

    def test_api_strategy_accepts_empty_and_scoped_payloads_and_rejects_bad_scope(self):
        headers = {"X-Bot-Request": "1"}
        with patch.object(self.application.models, "request_history", return_value=True) as mock_train:
            st1, _, _ = self._request("POST", "/api/strategy", {}, headers=headers)
            st2, _, _ = self._request("POST", "/api/strategy", {"scope": "orderbook", "all_models": True}, headers=headers)
        self.assertEqual(st1, 202)
        self.assertEqual(st2, 202)
        self.assertEqual(mock_train.call_count, 2)
        self.assertEqual(mock_train.call_args_list[0].kwargs, {"scope": "all_markets", "all_models": True, "live_quotes": []})
        self.assertEqual(mock_train.call_args_list[1].kwargs, {"scope": "orderbook", "all_models": True, "live_quotes": []})

        bad_st, _, _ = self._request("POST", "/api/strategy", {"scope": "invalid_scope"}, headers=headers)
        self.assertEqual(bad_st, 400)

        # Oversized payload (> 65536 bytes) on /v1/chat/completions returns 400
        oversized = json.dumps({"messages": [{"role": "user", "content": "x" * 70_000}]})
        ov_status, _, _ = self._request("POST", "/v1/chat/completions", oversized)
        self.assertEqual(ov_status, 400)

    def test_default_loopback_port_is_8766_for_app_and_desktop(self):
        self.assertEqual(desktop_module.PORT, 8766)
        with TemporaryDirectory() as folder:
            fake_server = MagicMock()
            fake_server.__enter__.return_value = fake_server
            fake_server.server_port = 8766
            fake_app = MagicMock()
            with (
                patch.object(sys, "argv", ["app.py", "--data-dir", folder]),
                patch.object(app_module, "single_workspace", return_value=nullcontext()),
                patch.object(app_module, "Server", return_value=fake_server) as mock_server,
                patch.object(app_module, "Application", return_value=fake_app),
            ):
                app_module.main()
            mock_server.assert_called_once_with((app_module.HOST, 8766), app_module.Handler)


if __name__ == "__main__":
    unittest.main()
