import json
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from autopilot import Autopilot
from champions import ChampionStore
from lifecycle import Lifecycle


REPORT = {
    "status": "complete",
    "ts": "2026-11-19T18:00:00+00:00",
    "initial_eur": 25,
    "qualified": False,
    "scope": "core",
    "venues_covered": ["Binance", "Kraken"],
    "models_trained": ["LightGBM"],
    "cleanup": {"created": 2, "deleted": 2, "remaining": 0, "verified": True},
    "markets": [{
        "symbol": "BTCEUR", "qualified": False,
        "folds": [{
            "labels": {"BUY": 10, "HOLD": 5, "SELL": 8},
            "results": [{"case": "base", "strategy": {"ending_eur": 22.0}}],
        }],
    }],
}


class FakeModels:
    def __init__(self):
        self.history = {"status": "complete", "report": REPORT, "ledger": []}
        self.live = {"status": "hold_only", "validation": {"unique_labels": 1,
                                                            "label_counts": {"HOLD": 122}}}
        self.cancel_calls = 0

    def snapshot(self):
        return {"history": dict(self.history), "live": dict(self.live), "sentiment": {}}

    def cancel_history(self):
        self.cancel_calls += 1
        self.history.update(status="idle", message="Training abgebrochen.")
        return True


class FakeAccount:
    def snapshot(self):
        return {"initial_eur": 25, "equity_eur": 24.85, "pnl_eur": -0.15,
                "trade_count": 0, "max_drawdown_pct": 0.78}


class FakeRouter:
    def __init__(self):
        self.calls = 0

    def review(self, payload):
        self.calls += 1
        return {"provider": "fake", "model": "fake-model",
                "data": {"verdict": "KEEP_PAPER", "summary": "ok", "next_experiment": "none"}}


class FakeApp:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.lock = RLock()
        self.research = {"status": "complete", "progress": {"percent": 100}}
        self.frame = {"quotes": [], "catalog": [], "venues": {}}
        self.models = FakeModels()
        self.account = FakeAccount()

    def _start_research(self, scope):
        raise AssertionError("Research must be skipped when the report is fresh")

    def _start_strategy(self, scope, all_models):
        self.models.history = {"status": "running", "progress": {"percent": 50}}
        self.models.history = {"status": "complete", "report": REPORT, "ledger": []}

    def _qualification_snapshot(self):
        return {"stats": {"closed_cycles": 0}, "advantage_eur": 0.0}

    def _live_gate_snapshot(self):
        return {"live_ready": False, "gates": [{"id": "drawdown_within_limit", "passed": True,
                                                "detail": "0.78 %"}]}

    def _allocation_snapshot(self):
        return {"allocated_eur": 0.0}


class AutopilotTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        (self.data / "models").mkdir()
        (self.data / "research_report.json").write_text(json.dumps({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "cleanup": {"verified": True},
            "holdout_signals": 10,
        }), encoding="utf-8")
        self.app = FakeApp(self.data)
        self.router = FakeRouter()
        self.autopilot = Autopilot(
            self.app,
            lifecycle=Lifecycle(self.data),
            router=self.router,
            champions=ChampionStore(self.data / "models"),
        )
        self.addCleanup(self.autopilot.stop_worker)

    def _wait_ready(self, timeout=12, cycle_id=None):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            snapshot = self.autopilot.snapshot()
            if (snapshot["state"] == "READY"
                    and (cycle_id is None or (snapshot.get("cycle") or {}).get("id") == cycle_id)):
                return snapshot
            time.sleep(0.05)
        self.fail(f"Autopilot not ready: {self.autopilot.snapshot()}")

    def test_full_cycle_and_second_cycle_without_downloads(self):
        self.autopilot.enable(scope="core", all_models=False, continuous=False)
        snapshot = self._wait_ready()
        self.assertFalse(snapshot["enabled"])
        report = json.loads((self.data / "autopilot" / "latest.json").read_text(encoding="utf-8"))
        self.assertTrue(report["ready"])
        self.assertTrue(report["results"]["research"]["skipped"])
        self.assertIn("cleanup", report["results"])
        self.assertFalse(report["results"]["validate"]["qualified"])
        self.assertEqual(report["results"]["paper_evaluate"]["trades"], 0)
        self.assertTrue((self.data / "autopilot" / "cycles" / f"{snapshot['cycle']['id']}.json").exists())
        self.assertGreaterEqual(self.router.calls, 1)

        self.autopilot.enable(scope="core", all_models=False, continuous=False)
        started = self.autopilot.snapshot()
        second = self._wait_ready(cycle_id=started["cycle"]["id"])
        history = (self.data / "autopilot" / "history.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(history), 2)
        self.assertNotEqual(second["cycle"]["id"], snapshot["cycle"]["id"])

    def test_invalid_scope_is_rejected(self):
        with self.assertRaises(ValueError):
            self.autopilot.enable(scope="unknown")

    def test_everything_cycle_plans_archive_training_swarm_ai_and_activation(self):
        cycle_id = self.autopilot.start_cycle(scope="everything", all_models=True, continuous=False)
        jobs = self.autopilot.queue.jobs(cycle_id=cycle_id, limit=50)
        kinds = {job["kind"] for job in jobs}
        self.assertTrue({"research", "train", "validate", "swarm", "ai_review",
                         "activate", "cleanup"} <= kinds)
        self.assertEqual(jobs[0]["payload"]["scope"], "everything")

    def test_everything_training_uses_full_history_scope(self):
        started = []
        self.app._start_strategy = lambda scope, all_models: started.append((scope, all_models))
        result = self.autopilot._train({"id": "job", "cycle_id": "cycle",
                                        "payload": {"scope": "everything", "all_models": True}})
        self.assertEqual(started, [("full_history", True)])
        self.assertEqual(result["scope"], "full_history")
        self.assertEqual(result["requested_scope"], "everything")

    def test_snapshot_strips_job_results_while_keeping_db_and_report(self):
        self.autopilot.enable(scope="core", all_models=False, continuous=False)
        snapshot = self._wait_ready()
        expected_keys = {
            "id", "cycle_id", "kind", "state", "progress",
            "message", "error", "created_at", "started_at", "finished_at",
        }
        self.assertTrue(snapshot["jobs"])
        for entry in snapshot["jobs"]:
            self.assertEqual(set(entry), expected_keys)
            self.assertNotIn("result", entry)
            self.assertNotIn("payload", entry)
        db_jobs = self.autopilot.queue.jobs(cycle_id=snapshot["cycle"]["id"])
        self.assertTrue(any(isinstance(item.get("result"), dict) for item in db_jobs))
        report = json.loads((self.data / "autopilot" / "latest.json").read_text(encoding="utf-8"))
        self.assertIn("validate", report["results"])

    def test_disable_cancels_running_history_and_restart_after_stop_or_cancel_creates_new_cycle(self):
        first_cycle = self.autopilot.start_cycle(scope="core", all_models=False, continuous=False)
        self.app.models.history = {"status": "running", "progress": {"percent": 20}}
        self.autopilot.disable(cancel=True)
        self.assertEqual(self.app.models.cancel_calls, 1)
        self.assertEqual(self.app.models.history["status"], "idle")

        restarted = self.autopilot.enable(scope="full_history", all_models=True, continuous=False)
        self.assertNotEqual(restarted["cycle"]["id"], first_cycle)
        self.assertEqual(restarted["cycle"]["scope"], "full_history")
        self.autopilot.disable(cancel=True)

        # Explicitly verify CANCELLED cycle state is also treated as non-active
        cancelled_cycle = self.autopilot.start_cycle(scope="core", all_models=False, continuous=False)
        self.autopilot.queue.update_cycle(cancelled_cycle, "CANCELLED")
        third = self.autopilot.enable(scope="core", all_models=False, continuous=False)
        self.assertNotEqual(third["cycle"]["id"], cancelled_cycle)

    def test_run_swarm_if_idle_evaluates_swarm_run_when_supported(self):
        def finish_claimed(run, _catalog, _stopping):
            self.autopilot.swarm._finish(run["id"], "COMPLETE")
            self.autopilot.swarm.running.clear()

        self.autopilot.swarm.start(candidate_budget=5, symbols=["BTCEUR"])
        with patch.object(self.autopilot.swarm, "run_claimed", side_effect=finish_claimed) as mock_run:
            self.assertTrue(self.autopilot._run_swarm_if_idle())
        mock_run.assert_called_once()

        run_id_2 = self.autopilot.swarm.start(candidate_budget=5, symbols=["BTCEUR"])
        evaluator = MagicMock()
        self.autopilot.champions.evaluate_swarm_run = evaluator
        with patch.object(self.autopilot.swarm, "run_claimed", side_effect=finish_claimed) as mock_run:
            self.assertTrue(self.autopilot._run_swarm_if_idle())
        mock_run.assert_called_once()
        evaluator.assert_called_once()
        self.assertEqual(evaluator.call_args.args[0]["id"], run_id_2)
        self.assertIn("markets", evaluator.call_args.args[0])
