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

    def test_snapshot_contains_allocation_and_live_gate_with_paper_only(self):
        snap = self.application.snapshot()
        self.assertEqual(snap["mode"], "PAPER_ONLY")
        self.assertIn("allocation", snap)
        self.assertIn("live_gate", snap)
        self.assertEqual(snap["live_gate"]["mode"], "PAPER_ONLY")
        self.assertFalse(snap["live_gate"]["armed"])
        self.assertFalse(snap["live_gate"]["live_ready"])
        self.assertEqual(len(snap["live_gate"]["gates"]), 5)

        st, _, state = self._request("GET", "/api/state")
        self.assertEqual(st, 200)
        self.assertEqual(state["mode"], "PAPER_ONLY")
        self.assertIn("allocation", state)
        self.assertEqual(state["live_gate"]["mode"], "PAPER_ONLY")

    def test_api_providers_role_and_strategy_coach(self):
        headers = {"X-Bot-Request": "1"}
        secret = "sk-openrouter-api-compat-secret"
        fast = self.application.providers.save({
            "preset": "ollama",
            "model": "qwen3:4b-instruct-2507-q4_K_M",
        })
        trainer = self.application.providers.save({
            "preset": "openrouter",
            "model": "openrouter/free",
            "api_key": secret,
        })

        # Assign analyst role via POST /api/providers/role
        st, _, res = self._request(
            "POST",
            "/api/providers/role",
            {"role": "analyst", "id": trainer["id"]},
            headers=headers,
        )
        self.assertEqual(st, 200)
        self.assertEqual(res["roles"]["analyst"], trainer["id"])
        self.assertNotIn(secret, json.dumps(res))

        # Invalid role returns 400
        bad_st, _, _ = self._request(
            "POST",
            "/api/providers/role",
            {"role": "admin", "id": fast["id"]},
            headers=headers,
        )
        self.assertEqual(bad_st, 400)

        # Remove trainer role and trigger /api/strategy/coach -> 202 with mocked review
        with patch("app.training_review", return_value={
            "verdict": "KEEP_PAPER",
            "summary": "Weiter im Spielgeld-Modus testen.",
            "actions": ["Mehr Umläufe sammeln"],
        }):
            coach_st, _, _ = self._request("POST", "/api/strategy/coach", {}, headers=headers)
            self.assertEqual(coach_st, 202)
            # Wait briefly for daemon coach thread
            for _ in range(40):
                if not self.application._trainer_review_running:
                    break
                import time
                time.sleep(0.05)

        _, _, state = self._request("GET", "/api/state")
        self.assertEqual(state["ai"]["trainer_review"]["verdict"], "KEEP_PAPER")
        self.assertNotIn(secret, json.dumps(state))

        # Clear trainer and analyst roles -> /api/strategy/coach returns 409 when unconfigured
        self.application.providers.remove(trainer["id"])
        self.application.providers.remove(fast["id"])
        no_trainer_st, _, _ = self._request("POST", "/api/strategy/coach", {}, headers=headers)
        self.assertEqual(no_trainer_st, 409)

    def test_api_allocation_and_live_gate_409_guard_and_200_disarm(self):
        headers = {"X-Bot-Request": "1"}

        # Seed quotes & catalog on application frame to exercise /api/allocation
        with self.application.lock:
            self.application.frame["catalog"] = [
                {"venue": "Binance", "symbol": "BTC", "pair": "BTCEUR", "min_quote": 5.0, "eligible": True},
                {"venue": "Bitvavo", "symbol": "ETH", "pair": "ETHEUR", "min_quote": 5.0, "eligible": True},
            ]
            self.application.frame["quotes"] = [
                {"venue": "Binance", "symbol": "BTC", "bid": 100.0, "ask": 100.1, "bid_size": 3.0, "ask_size": 3.0},
                {"venue": "Bitvavo", "symbol": "ETH", "bid": 50.0, "ask": 50.05, "bid_size": 5.0, "ask_size": 5.0},
            ]

        alloc_st, _, alloc_body = self._request(
            "POST",
            "/api/allocation",
            {"budget_eur": 40, "max_coin_share": 0.45, "reserve_share": 0.25, "max_daily_loss_eur": 6},
            headers=headers,
        )
        self.assertEqual(alloc_st, 200)
        self.assertEqual(alloc_body["allocation"]["budget_eur"], 40.0)
        self.assertEqual(alloc_body["allocation"]["reserve_eur"], 10.0)
        self.assertEqual(alloc_body["allocation"]["deployable_eur"], 30.0)
        self.assertEqual(alloc_body["live_gate"]["mode"], "PAPER_ONLY")
        self.assertEqual(alloc_body["live_gate"]["config"]["max_daily_loss_eur"], 6.0)

        bad_alloc_st, _, _ = self._request(
            "POST",
            "/api/allocation",
            {"budget_eur": 2},
            headers=headers,
        )
        self.assertEqual(bad_alloc_st, 400)

        # 409 guard when paper gates are unmet even with exact confirmation
        refuse_st, _, refuse_body = self._request(
            "POST",
            "/api/live-gate",
            {"armed": True, "confirm": "ECHTGELD-FREIGABE"},
            headers=headers,
        )
        self.assertEqual(refuse_st, 409)
        self.assertEqual(refuse_body["live_gate"]["mode"], "PAPER_ONLY")
        self.assertFalse(refuse_body["live_gate"]["armed"])

        # Satisfy the 4 paper gates, test 409 on wrong confirm, then 200 arm, then 200 Kill-Switch disarm
        ready_strategy = {
            "history": {
                "ledger": [{"cleanup": {"verified": True}} for _ in range(3)],
                "report": {"qualified": True},
            }
        }
        ready_qual = {"advantage_eur": 0.5, "stats": {"closed_cycles": 5, "closed_cycle_net_eur": 0.4}}
        with (
            patch.object(self.application.models, "snapshot", return_value=ready_strategy),
            patch.object(self.application, "_qualification_snapshot", return_value=ready_qual),
        ):
            wrong_st, _, wrong_body = self._request(
                "POST",
                "/api/live-gate",
                {"armed": True, "confirm": "WRONG"},
                headers=headers,
            )
            self.assertEqual(wrong_st, 409)
            self.assertFalse(wrong_body["live_gate"]["armed"])

            arm_st, _, arm_body = self._request(
                "POST",
                "/api/live-gate",
                {"armed": True, "confirm": "ECHTGELD-FREIGABE"},
                headers=headers,
            )
            self.assertEqual(arm_st, 200)
            self.assertEqual(arm_body["mode"], "PAPER_ONLY")
            self.assertTrue(arm_body["armed"])

            disarm_st, _, disarm_body = self._request(
                "POST",
                "/api/live-gate",
                {"armed": False},
                headers=headers,
            )
            self.assertEqual(disarm_st, 200)
            self.assertEqual(disarm_body["mode"], "PAPER_ONLY")
            self.assertFalse(disarm_body["armed"])


if __name__ == "__main__":
    unittest.main()
