import io
import json
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import app as app_module
from model_services import ModelServices
from providers import ProviderError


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

    def test_autopilot_api_exposes_legacy_swarm_candidate_as_not_approved(self):
        path = self.data_dir / "models"
        path.mkdir(parents=True)
        (path / "champions.json").write_text(json.dumps({
            "version": 1,
            "markets": {"BREVEUR": {
                "symbol": "BREVEUR", "market": "Bitvavo:BREVEUR",
                "score_eur": 35.6513, "source": "strategy_swarm",
                "qualified": True, "passed_at_25": True,
            }},
        }), encoding="utf-8")
        status, _, raw = self._request("GET", "/api/autopilot")
        self.assertEqual(status, 200)
        candidate = json.loads(raw)["candidate"]
        self.assertEqual(candidate["symbol"], "BREVEUR")
        self.assertFalse(candidate["qualified"])
        self.assertTrue(candidate["holdout_passed"])
        self.assertFalse(candidate["approved"])
        self.assertFalse(candidate["promotion_allowed"])
        self.assertEqual(candidate["status"], "not_approved")

    def test_autopilot_report_endpoint_preserves_historical_candidate_identity(self):
        models = self.data_dir / "models"
        models.mkdir(parents=True)
        (models / "champions.json").write_text(json.dumps({
            "version": 1,
            "markets": {"BREVEUR": {
                "symbol": "BREVEUR", "score_eur": 35.6513,
                "source": "strategy_swarm", "qualified": True,
            }},
        }), encoding="utf-8")
        output = self.data_dir / "autopilot"
        output.mkdir(parents=True, exist_ok=True)
        (output / "latest.json").write_text(json.dumps({
            "version": 2, "ready": True,
            "results": {
                "paper_evaluate": {"candidate": {
                    "symbol": "BREVEUR", "source": "strategy_swarm",
                    "qualified": True,
                }, "promotion_allowed": True},
                "validate": {"champion": {"best": {
                    "symbol": "TWTEUR", "source": "strategy_swarm",
                    "qualified": True,
                }, "champions": 4}},
            },
        }), encoding="utf-8")
        status, _, raw = self._request("GET", "/api/autopilot/report")
        self.assertEqual(status, 200)
        report = json.loads(raw)
        self.assertEqual(report["approval_status"], "not_approved")
        self.assertFalse(report["promotion_allowed"])
        self.assertFalse(report["candidate"]["approved"])
        self.assertEqual(report["candidate"]["symbol"], "BREVEUR")
        paper = report["results"]["paper_evaluate"]
        self.assertFalse(paper["candidate"]["qualified"])
        self.assertTrue(paper["candidate"]["holdout_passed"])
        self.assertFalse(paper["promotion_allowed"])
        validate = report["results"]["validate"]
        self.assertEqual(validate["champion"]["best"]["symbol"], "TWTEUR")
        self.assertFalse(validate["champion"]["best"]["qualified"])
        self.assertEqual(validate["champion"]["champions"], 0)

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
        self.assertIn(b"Alles trainieren", raw)
        self.assertIn(b"Spreadwerk", raw)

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

    def test_one_click_pipeline_starts_everything(self):
        with patch.object(self.application.autopilot, "enable",
                          return_value={"enabled": True}) as enable:
            status, _, raw = self._request("POST", "/api/pipeline", {})
        self.assertEqual(status, 202, raw)
        self.assertTrue(json.loads(raw)["ok"])
        enable.assert_called_once_with(scope="everything", all_models=True, continuous=False,
                                       wait_for_quotes=True)
        rejected, _, _ = self._request("POST", "/api/pipeline", {"scope": "core"})
        self.assertEqual(rejected, 400)

    def test_one_click_pipeline_can_enable_persistent_training(self):
        with patch.object(self.application.autopilot, "enable",
                          return_value={"enabled": True}) as enable:
            status, _, raw = self._request("POST", "/api/pipeline", {"continuous": True})
        self.assertEqual(status, 202, raw)
        enable.assert_called_once_with(scope="everything", all_models=True, continuous=True,
                                       wait_for_quotes=True)
        rejected, _, _ = self._request("POST", "/api/pipeline", {"continuous": "true"})
        self.assertEqual(rejected, 400)

    def test_training_prepare_adds_an_installed_local_model_only_once(self):
        with (patch("app.local_ai.running", return_value=True),
              patch("app.local_ai.models", return_value=["qwen3:0.6b", "cloud-example"]) as available):
            self.application._prepare_free_training_providers()
            self.application._prepare_free_training_providers()
        available.assert_called_once()
        profiles = self.application.providers.snapshot()["profiles"]
        self.assertEqual([(p["preset"], p["model"]) for p in profiles], [("ollama", "qwen3:0.6b")])
        self.assertTrue(self.application.models.news_wake.is_set())

    def test_provider_prepare_wires_connected_ai_to_training(self):
        profile = self.application.providers.save({
            "preset": "openrouter", "model": "openrouter/free",
            "api_key": "or-test-key", "role": "none",
        })
        status, _, raw = self._request("POST", "/api/providers/prepare", {})
        self.assertEqual(status, 200, raw)
        payload = json.loads(raw)
        self.assertTrue(payload["ok"])
        self.assertGreaterEqual(payload["ready"], 1)
        self.assertEqual(payload["roles"]["trainer"], profile["id"])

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

    def test_server_daemon_threads_connection_timeout_and_allocation_champions_compat(self):
        self.assertTrue(app_module.Server.daemon_threads)
        self.assertTrue(self.server.daemon_threads)

        fake_conn = MagicMock()
        handler = object.__new__(app_module.Handler)
        handler.connection = fake_conn
        with patch.object(app_module.BaseHTTPRequestHandler, "setup", return_value=None):
            handler.setup()
        fake_conn.settimeout.assert_called_once_with(15)

        seen_kwargs = []

        def fake_no_champions(budget, quotes, catalog, *, strategy_report=None,
                              qualification=None, max_coin_share=0.40,
                              reserve_share=0.20, current_balances=None):
            seen_kwargs.append("no_champions")
            return {"allocated_eur": 0.0}

        def fake_with_champions(budget, quotes, catalog, *, strategy_report=None,
                                qualification=None, max_coin_share=0.40,
                                reserve_share=0.20, current_balances=None, champions=None):
            seen_kwargs.append(("champions", champions))
            return {"allocated_eur": 0.0, "has_champions": champions is not None}

        with patch.object(app_module, "compute_allocation", fake_no_champions):
            self.application._allocation_snapshot()
        with patch.object(app_module, "compute_allocation", fake_with_champions):
            res = self.application._allocation_snapshot()
        self.assertEqual(seen_kwargs[0], "no_champions")
        self.assertEqual(seen_kwargs[1][0], "champions")
        self.assertIsInstance(seen_kwargs[1][1], dict)
        self.assertTrue(res["has_champions"])

        # Verify short-TTL snapshot cache and command() invalidation
        self.application._snapshot_at = 0.0
        first_snap = self.application.snapshot()
        self.assertIs(self.application._snapshot_cache, first_snap)
        self.assertEqual(self.application._snapshot_rev, self.application.revision)
        with patch.object(self.application.account, "snapshot", side_effect=AssertionError("cache should hit")):
            second_snap = self.application.snapshot()
        self.assertIs(second_snap, first_snap)
        self.application.command("/api/run", {"running": False})
        self.assertEqual(self.application._snapshot_at, 0.0)

    def test_strategy_cancel_endpoint_and_agent_swarm_commands(self):
        bad_st, _, _ = self._request("POST", "/api/strategy/cancel", {"unexpected": True})
        self.assertEqual(bad_st, 400)
        forbid_st, _, _ = self._request("POST", "/api/strategy/cancel", {}, {"Origin": "https://evil.example"})
        self.assertEqual(forbid_st, 403)

        fake_proc = MagicMock()
        fake_proc.poll.return_value = None
        self.application.models.train_proc = fake_proc
        self.application.models.history.update(status="running", message="läuft")
        self.application.autopilot.queue.set_meta("enabled", True)
        self.application.autopilot.start_cycle(scope="core", all_models=False, continuous=False)

        status, _, raw = self._request("POST", "/api/strategy/cancel", {})
        self.assertEqual(status, 202)
        self.assertTrue(json.loads(raw)["ok"])
        fake_proc.terminate.assert_called_once()
        snap = self.application.models.snapshot()
        self.assertEqual(snap["history"]["status"], "idle")
        self.assertEqual(snap["history"]["message"], "Training abgebrochen.")
        self.assertFalse(self.application.autopilot.enabled)

        # Verify start_swarm and stop_swarm work via _AGENT_COMMAND_RE in agent API
        with patch.object(self.application.autopilot, "start_worker"):
            st_start, _, body_start = self._request("POST", "/v1/chat/completions", {
                "model": "spreadwerk-operator",
                "messages": [{"role": "user", "content": "Bitte start_swarm jetzt ausführen"}],
            })
            self.assertEqual(st_start, 200)
            msg_start = json.loads(body_start)["choices"][0]["message"]["content"]
            self.assertIn('"command": "start_swarm"', msg_start)
            self.assertIn('"accepted": true', msg_start)
            self.assertEqual(self.application.autopilot.swarm.snapshot()["status"], "QUEUED")

            st_stop, _, body_stop = self._request("POST", "/v1/chat/completions", {
                "model": "spreadwerk-operator",
                "messages": [{"role": "user", "content": "Bitte stop_swarm jetzt ausführen"}],
            })
            self.assertEqual(st_stop, 200)
            msg_stop = json.loads(body_stop)["choices"][0]["message"]["content"]
            self.assertIn('"command": "stop_swarm"', msg_stop)
            self.assertIn('"accepted": true', msg_stop)
            self.assertEqual(self.application.autopilot.swarm.snapshot()["status"], "CANCELLED")

    def test_coach_and_training_complete_fallback_on_429_and_automatic_policy(self):
        or_prof = self.application.providers.save({
            "preset": "openrouter",
            "model": "openrouter/free",
            "api_key": "sk-or-test-fallback",
            "role": "trainer",
        })
        free_prof = self.application.providers.save({
            "preset": "freellmapi",
            "base_url": "http://localhost:3001/v1",
            "model": "auto",
            "role": "analyst",
        })
        self.assertTrue(or_prof["id"] and free_prof["id"])

        calls = []

        def fake_review(config, summary):
            calls.append((config.preset, config.model))
            if config.preset == "openrouter":
                raise ProviderError("Anfragelimit (HTTP 429)", http_status=429)
            return {
                "verdict": "KEEP_PAPER",
                "summary": "Fallback auf FreeLLMAPI erfolgreich.",
                "actions": ["Weiter beobachten"],
            }

        with patch("app.training_review", side_effect=fake_review):
            st, _, _ = self._request("POST", "/api/strategy/coach", {})
            self.assertEqual(st, 202)
            for _ in range(40):
                if not self.application._trainer_review_running:
                    break
                time.sleep(0.05)

        self.assertEqual(calls, [("openrouter", "openrouter/free"), ("freellmapi", "auto")])
        review = self.application.snapshot()["ai"]["trainer_review"]
        self.assertEqual(review["status"], "complete")
        self.assertEqual(review["provider"], "FreeLLMAPI")

        # Automatic review skips paid and unverified gateway profiles.
        paid_prof = self.application.providers.save({
            "preset": "openai",
            "model": "gpt-4.1",
            "api_key": "unit-test-key",
            "role": "trainer",
        })
        local_prof = self.application.providers.save({
            "preset": "ollama",
            "model": "qwen3:4b",
            "role": "analyst",
        })
        self.assertTrue(paid_prof["id"] and local_prof["id"])

        auto_calls = []

        def fake_auto_review(config, summary):
            auto_calls.append((config.base_url, config.model))
            return {
                "verdict": "TUNE_FEATURES",
                "summary": "Automatischer lokaler Ollama-Fallback.",
                "actions": ["Features prüfen"],
            }

        with patch("app.training_review", side_effect=fake_auto_review):
            self.application._on_training_complete({"qualified": False})
            for _ in range(40):
                if not self.application._trainer_review_running:
                    break
                time.sleep(0.05)

        self.assertEqual(auto_calls, [(local_prof["base_url"], "qwen3:4b")])
        self.assertEqual(self.application.snapshot()["ai"]["trainer_review"]["model"], "qwen3:4b")

    def test_model_services_snapshot_no_disk_write_and_live_recovery_and_cancel(self):
        with TemporaryDirectory() as folder:
            services = ModelServices(Path(folder))
            services.live_view = {"status": "shadow", "action": "HOLD", "ts": time.time()}
            snap = services.snapshot()
            self.assertEqual(snap["live"]["status"], "shadow")
            self.assertFalse((services.output / "live_shadow.json").exists())

            # First child raises OSError on write & close; second child succeeds, writes live_shadow.json, then stops
            class BrokenPipeStream:
                def write(self, _data):
                    raise OSError("broken pipe")

                def flush(self):
                    pass

                def close(self):
                    raise OSError("close failed")

            class BrokenStdout:
                def readline(self):
                    return ""

                def close(self):
                    raise OSError("stdout close failed")

            broken_proc = MagicMock()
            broken_proc.poll.return_value = None
            broken_proc.stdin = BrokenPipeStream()
            broken_proc.stdout = BrokenStdout()

            class GoodStdout:
                def readline(self):
                    services.stopped.set()
                    return json.dumps({"status": "shadow", "action": "HOLD"}) + "\n"

                def close(self):
                    pass

            good_proc = MagicMock()
            good_proc.poll.return_value = None
            good_proc.stdin = io.StringIO()
            good_proc.stdout = GoodStdout()

            services.live_queue.put({"second": 1})
            services.live_queue.put({"second": 2})
            waits = []
            orig_is_set = services.stopped.is_set
            with (
                patch.object(services, "_spawn", side_effect=[broken_proc, good_proc]),
                patch.object(services.stopped, "wait", side_effect=lambda sec: waits.append(sec) or orig_is_set()),
            ):
                services._live()

            self.assertEqual(waits, [3])
            self.assertTrue((services.output / "live_shadow.json").is_file())
            self.assertEqual(services.live_view["status"], "shadow")

            # Bounded auto-restart stops after 5 restarts (6 total spawns)
            services2 = ModelServices(Path(folder))
            always_fail = MagicMock()
            always_fail.poll.return_value = 1
            always_fail.stdin = BrokenPipeStream()
            always_fail.stdout = BrokenStdout()
            for i in range(2):
                services2.live_queue.put({"second": i})
            waits2 = []
            orig_is_set2 = services2.stopped.is_set
            with (
                patch.object(services2, "_spawn", return_value=always_fail) as mock_spawn,
                patch.object(services2.stopped, "wait", side_effect=lambda sec: waits2.append(sec) or orig_is_set2()),
            ):
                services2._live()
            self.assertEqual(mock_spawn.call_count, 6)
            self.assertEqual(waits2, [3, 3, 3, 3, 3])
            self.assertEqual(services2.live_view["status"], "error")

            # cancel_history terminates train_proc and prevents _history from overwriting idle with error
            services3 = ModelServices(Path(folder))
            fake_train = MagicMock()
            fake_train.poll.side_effect = [None, 1, 1]
            fake_train.stdin = None
            fake_train.stdout = io.StringIO("")

            def fake_wait(timeout=None):
                services3.train_proc = fake_train
                services3.cancel_history()
                return -15

            fake_train.wait.side_effect = fake_wait
            services3.history.update(status="running")
            with patch.object(services3, "_spawn", return_value=fake_train):
                services3._history(scope="core", all_models=False)
            fake_train.terminate.assert_called_once()
            self.assertEqual(services3.history["status"], "idle")
            self.assertEqual(services3.history["message"], "Training abgebrochen.")
