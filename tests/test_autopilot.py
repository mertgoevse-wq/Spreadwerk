import json
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, RLock
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from autopilot import Autopilot, DAY_SECONDS, FULL_RETRY_SECONDS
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

    def history_worker_alive(self):
        return True


class FakeAccount:
    def snapshot(self):
        return {"initial_eur": 25, "equity_eur": 24.85, "pnl_eur": -0.15,
                "trade_count": 0, "max_drawdown_pct": 0.78}


class FakeRouter:
    def __init__(self):
        self.calls = 0

    def review(self, payload, **options):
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
        self.running = False
        self.research_cancel = Event()
        self.started_scopes = []

    def _start_research(self, scope):
        raise AssertionError("Research must be skipped when the report is fresh")

    def _start_strategy(self, scope, all_models):
        self.started_scopes.append((scope, all_models))
        self.models.history = {"status": "running", "progress": {"percent": 50}}
        self.models.history = {"status": "complete", "report": REPORT, "ledger": []}

    def _set_running(self, value):
        self.running = bool(value)

    def _start_paper(self):
        self.running = True

    def _paper_account_snapshot(self):
        return self.account.snapshot()

    def _qualification_snapshot(self):
        return {"stats": {"closed_cycles": 0}, "advantage_eur": 0.0}

    def _live_gate_snapshot(self):
        return {"live_ready": False, "gates": [{"id": "drawdown_within_limit", "passed": True,
                                                "detail": "0.78 %"}]}

    def _allocation_snapshot(self):
        return {"allocated_eur": 0.0, "eligible_count": 0}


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
        self.assertEqual(report["approval_status"], "not_approved")
        self.assertFalse(report["promotion_allowed"])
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

    def test_latest_report_normalizes_history_without_replacing_its_candidate(self):
        models = self.data / "models"
        models.mkdir(exist_ok=True)
        (models / "champions.json").write_text(json.dumps({
            "version": 1,
            "markets": {"XRPEUR": {
                "symbol": "XRPEUR", "score_eur": 99.0,
                "source": "strategy_swarm", "qualified": True,
            }},
        }), encoding="utf-8")
        output = self.data / "autopilot"
        output.mkdir(parents=True, exist_ok=True)
        (output / "latest.json").write_text(json.dumps({
            "version": 1, "ready": True,
            "results": {
                "paper_evaluate": {
                    "candidate": {
                        "symbol": "BREVEUR", "source": "strategy_swarm",
                        "qualified": True, "holdout_passed": True,
                    },
                    "promotion_allowed": True, "trades": 0,
                },
                "validate": {"champion": {
                    "best": {
                        "symbol": "TWTEUR", "source": "strategy_swarm",
                        "qualified": True,
                    },
                    "champions": 4, "candidates": 4,
                }},
            },
        }), encoding="utf-8")

        first = self.autopilot.latest_report()
        self.assertEqual(first, self.autopilot.latest_report())
        self.assertEqual(first["approval_status"], "not_approved")
        self.assertFalse(first["promotion_allowed"])
        self.assertEqual(first["candidate"]["symbol"], "BREVEUR")
        self.assertFalse(first["candidate"]["qualified"])
        self.assertFalse(first["candidate"]["approved"])
        paper = first["results"]["paper_evaluate"]
        self.assertEqual(paper["candidate"]["symbol"], "BREVEUR")
        self.assertFalse(paper["candidate"]["qualified"])
        self.assertTrue(paper["candidate"]["holdout_passed"])
        self.assertFalse(paper["promotion_allowed"])
        self.assertEqual(paper["trades"], 0)
        validate = first["results"]["validate"]
        self.assertEqual(validate["champion"]["best"]["symbol"], "TWTEUR")
        self.assertFalse(validate["champion"]["best"]["qualified"])
        self.assertEqual(validate["champion"]["champions"], 0)

    def test_normalize_saved_reports_repairs_every_job_state(self):
        output = self.data / "autopilot"
        cycles = output / "cycles"
        cycles.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1, "cycle_id": "historic-1", "ready": True,
            "candidate": {
                "symbol": "BREVEUR", "source": "strategy_swarm",
                "qualified": True, "holdout_passed": True,
            },
            "jobs": [
                {"kind": "data_check", "state": "COMPLETED"},
                {"kind": "paper_evaluate", "state": "COMPLETED"},
                {"kind": "report", "state": "RUNNING"},
                {"kind": "cleanup", "state": "QUEUED"},
            ],
            "results": {},
        }
        for path in (output / "latest.json", cycles / "historic-1.json"):
            path.write_text(json.dumps(payload), encoding="utf-8")

        class CompletedQueue:
            @staticmethod
            def jobs(cycle_id, limit):
                return [
                    {"kind": kind, "state": "COMPLETED", "progress": 100.0}
                    for kind in ("data_check", "paper_evaluate", "report", "cleanup")
                ]

        changed = Autopilot.normalize_saved_reports(self.data, queue=CompletedQueue())
        self.assertEqual(len(changed), 2)
        for path in (output / "latest.json", cycles / "historic-1.json"):
            report = json.loads(path.read_text(encoding="utf-8"))
            self.assertTrue(report["ready"])
            self.assertTrue(report["jobs"])
            self.assertTrue(all(job["state"] == "COMPLETED" for job in report["jobs"]))
            self.assertEqual(report["candidate"]["symbol"], "BREVEUR")
            self.assertEqual(report["candidate"]["status"], "not_approved")
            self.assertFalse(report["candidate"]["approved"])
            self.assertFalse(report["promotion_allowed"])

    def test_normalize_saved_reports_preserves_a_genuine_future_approval(self):
        output = self.data / "autopilot"
        output.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1, "cycle_id": "approval-1", "ready": True,
            "candidate": {
                "symbol": "WFTEST", "source": "walk_forward",
                "qualified": True, "approved": True, "live_ready": True,
                "promotion_allowed": True,
            },
            "jobs": [{"kind": "report", "state": "RUNNING"}],
            "results": {},
        }
        path = output / "latest.json"
        path.write_text(json.dumps(payload), encoding="utf-8")

        class CompletedQueue:
            @staticmethod
            def jobs(cycle_id, limit):
                return [{"kind": "report", "state": "COMPLETED", "progress": 100.0}]

        Autopilot.normalize_saved_reports(self.data, queue=CompletedQueue())
        report = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(report["candidate"]["qualified"])
        self.assertTrue(report["candidate"]["approved"])
        self.assertTrue(report["candidate"]["live_ready"])
        self.assertTrue(report["candidate"]["promotion_allowed"])
        self.assertEqual(report["candidate"]["status"], "approved")

    def test_cycle_report_shows_current_candidate_as_not_approved_and_terminal(self):
        models = self.data / "models"
        models.mkdir(exist_ok=True)
        (models / "champions.json").write_text(json.dumps({
            "version": 1,
            "markets": {"BREVEUR": {
                "symbol": "BREVEUR", "score_eur": 35.65,
                "source": "strategy_swarm", "qualified": True,
                "holdout_passed": True,
            }},
        }), encoding="utf-8")

        self.autopilot.enable(scope="core", all_models=False, continuous=False)
        self._wait_ready()
        report = json.loads((self.data / "autopilot" / "latest.json").read_text(encoding="utf-8"))
        candidate = report["candidate"]
        self.assertEqual(candidate["symbol"], "BREVEUR")
        self.assertFalse(candidate["qualified"])
        self.assertTrue(candidate["holdout_passed"])
        self.assertFalse(candidate["approved"])
        self.assertEqual(candidate["status"], "not_approved")
        self.assertEqual(report["approval_status"], "not_approved")
        self.assertFalse(report["promotion_allowed"])
        paper = report["results"]["paper_evaluate"]
        self.assertEqual(paper["candidate"]["symbol"], "BREVEUR")
        self.assertFalse(paper["promotion_allowed"])
        jobs = {job["kind"]: job["state"] for job in report["jobs"]}
        self.assertTrue(jobs)
        self.assertNotIn("RUNNING", jobs.values())
        self.assertEqual(jobs["report"], "COMPLETED")
        self.assertEqual(jobs["cleanup"], "COMPLETED")

    def test_final_report_does_not_leave_report_or_cleanup_running(self):
        self.autopilot.enable(scope="core", all_models=False, continuous=False)
        self._wait_ready()
        deadline = time.monotonic() + 5
        report = {}
        while time.monotonic() < deadline:
            report = json.loads((self.data / "autopilot" / "latest.json").read_text(encoding="utf-8"))
            jobs = {job["kind"]: job["state"] for job in report.get("jobs", ())}
            if jobs.get("cleanup") == "COMPLETED" and jobs.get("report") == "COMPLETED":
                break
            time.sleep(0.05)
        self.assertEqual(report["ready"], True)
        self.assertEqual({job["kind"]: job["state"] for job in report["jobs"]},
                         {kind: "COMPLETED" for kind in (
                             "data_check", "research", "train", "validate",
                             "paper_evaluate", "ai_review", "cleanup", "report")})

    def test_invalid_scope_is_rejected(self):
        with self.assertRaises(ValueError):
            self.autopilot.enable(scope="unknown")

    def test_everything_cycle_plans_training_first_swarm_ai_activation_and_archive_tail(self):
        cycle_id = self.autopilot.start_cycle(scope="everything", all_models=True, continuous=False)
        jobs = self.autopilot.queue.jobs(cycle_id=cycle_id, limit=50)
        kinds = {job["kind"] for job in jobs}
        self.assertTrue({"train_core", "train", "validate", "swarm", "ai_review",
                         "activate", "cleanup", "archive_tail"} <= kinds)
        self.assertNotIn("research", kinds)
        warmup = next(job for job in jobs if job["kind"] == "train_core")
        self.assertEqual(warmup["payload"]["scope"], "core")
        full = next(job for job in jobs if job["kind"] == "train")
        self.assertEqual(full["payload"]["scope"], "everything")

    def test_everything_chain_runs_without_downloads_in_planned_order(self):
        def finish_claimed(run, _catalog, _stopping):
            self.autopilot.swarm._finish(run["id"], "COMPLETE")
            self.autopilot.swarm.running.clear()

        evaluator = MagicMock()
        self.autopilot.champions.evaluate_swarm_run = evaluator
        with patch.object(self.autopilot.swarm, "run_claimed", side_effect=finish_claimed), \
                patch.object(self.app, "_start_research") as start_research:
            self.autopilot.enable(scope="everything", all_models=True, continuous=False)
            cycle_id = self.autopilot.snapshot()["cycle"]["id"]
            snapshot = self._wait_ready(cycle_id=cycle_id, timeout=30)

        self.assertFalse(snapshot["enabled"])
        jobs = self.autopilot.queue.jobs(cycle_id=cycle_id, limit=50)
        order = [job["kind"] for job in sorted(jobs, key=lambda job: job["created_at"])]
        self.assertEqual(order, ["data_check", "train_core", "train", "validate", "research_gates", "swarm",
                                 "paper_evaluate", "ai_review", "activate", "cleanup",
                                 "archive_tail", "report"])
        self.assertEqual(self.app.started_scopes, [("core", True), ("full_history", True)])
        report = json.loads((self.data / "autopilot" / "latest.json").read_text(encoding="utf-8"))
        self.assertTrue(report["ready"])
        self.assertEqual(report["jobs"][-1]["kind"], "report")
        self.assertEqual(report["jobs"][-1]["state"], "COMPLETED")
        self.assertNotIn("RUNNING", {job["state"] for job in report["jobs"]})
        self.assertTrue(report["results"]["activate"]["paper_running"])
        self.assertTrue(self.app.running)
        self.assertEqual(report["results"]["ai_review"]["provider"], "fake")
        self.assertFalse(report["results"]["ai_review"]["council"]["order_permission"])
        self.assertEqual(report["results"]["swarm"]["status"], "COMPLETE")
        self.assertTrue(report["results"]["archive_tail"]["started"])
        self.assertFalse(report["results"]["archive_tail"]["blocking"])
        start_research.assert_called_once_with("all")
        evaluator.assert_called_once()
        self.assertGreaterEqual(self.router.calls, 1)

    def test_cancel_owned_keeps_foreign_research_alive(self):
        self.app.research = {"status": "running", "progress": {"percent": 10}}
        self.autopilot.start_cycle(scope="core", all_models=False, continuous=False)
        self.autopilot.queue.set_meta("enabled", True)
        self.assertTrue(self.autopilot.cancel_owned())
        self.assertFalse(self.app.research_cancel.is_set())

    def test_automatic_full_cycle_waits_for_fresh_quotes_and_can_stop_while_waiting(self):
        snapshot = self.autopilot.enable(scope="everything", all_models=True, continuous=True)
        self.assertTrue(snapshot["waiting_for_data"])
        self.assertEqual(self.app.started_scopes, [])
        self.assertIsNone(self.autopilot.snapshot()["current"])
        self.assertTrue(self.autopilot.cancel_owned())
        self.assertFalse(self.autopilot.snapshot()["waiting_for_data"])
        self.assertEqual(self.autopilot.snapshot()["cycle"]["state"], "STOPPED")

    def test_recurring_full_retries_after_delay_then_repeats_on_new_data(self):
        scheduler = self.autopilot
        cycle = {"id": "completed", "scope": "everything", "state": "READY", "created_at": DAY_SECONDS}
        jobs = [{"finished_at": 2 * DAY_SECONDS + 50}]
        self.assertEqual(scheduler._full_due_at(cycle, jobs, "READY"), 3 * DAY_SECONDS)
        self.assertEqual(scheduler._full_due_at(cycle, jobs, "FAILED"), 2 * DAY_SECONDS + 50 + FULL_RETRY_SECONDS)
        scheduler.queue.set_meta("enabled", True)
        scheduler.queue.set_meta("continuous", True)
        with (patch.object(scheduler.queue, "latest_cycle", return_value=cycle),
              patch.object(scheduler.queue, "jobs", return_value=jobs),
              patch.object(scheduler, "start_cycle") as start,
              patch("autopilot.time", return_value=3 * DAY_SECONDS)):
            scheduler._repeat_full(cycle, "READY")
            start.assert_not_called()
            self.app.frame["quotes"] = [{"ts": 3 * DAY_SECONDS}]
            scheduler._repeat_full(cycle, "READY")
            start.assert_called_once_with(scope="everything", all_models=True, continuous=True)

    def test_cancel_owned_stops_pipeline_research_and_swarm(self):
        self.app.research = {"status": "running"}
        self.autopilot.start_cycle(scope="everything", all_models=True, continuous=False)
        self.autopilot.queue.set_meta("enabled", True)
        self.autopilot.owned_research_job = "pipeline-research"
        self.autopilot.swarm.cancel = MagicMock(return_value=True)
        self.assertTrue(self.autopilot.cancel_owned())
        self.assertTrue(self.app.research_cancel.is_set())
        self.autopilot.swarm.cancel.assert_called_once()
        self.assertIsNone(self.autopilot.owned_research_job)

    def test_everything_training_uses_full_history_scope(self):
        started = []
        self.app._start_strategy = lambda scope, all_models: started.append((scope, all_models))
        result = self.autopilot._train({"id": "job", "cycle_id": "cycle",
                                        "payload": {"scope": "everything", "all_models": True}})
        self.assertEqual(started, [("full_history", True)])
        self.assertEqual(result["scope"], "full_history")
        self.assertEqual(result["requested_scope"], "everything")

    def test_dead_training_worker_fails_the_job_instead_of_waiting_for_the_timeout(self):
        self.app.models.history = {"status": "running", "progress": {"percent": 95}}
        self.app.models.history_worker_alive = lambda: False
        with self.assertRaises(RuntimeError):
            self.autopilot._wait_models({"id": "stalled", "cycle_id": "stalled"})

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
