import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import train_all_models as suite  # noqa: E402


class SuiteStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "models").mkdir()

    def test_state_records_run_id_reason_and_artifact_hash(self):
        artifact = self.root / "models" / "crypto_daily.json"
        artifact.write_text('{"markets": []}', encoding="utf-8")
        state = suite.SuiteState(None, self.root, run_id="abc123")
        state.model("lightgbm", "trained", reason="Walk-Forward abgeschlossen.", artifact=artifact)
        data = json.loads((self.root / "models" / "train_all_state.json").read_text(encoding="utf-8"))
        self.assertEqual(data["run_id"], "abc123")
        model = next(row for row in data["models"] if row["key"] == "lightgbm")
        self.assertEqual(model["status"], "trained")
        self.assertEqual(model["reason"], "Walk-Forward abgeschlossen.")
        self.assertEqual(len(model["artifact_hash"]), 16)
        ledger = (self.root / "models" / "suite_ledger.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(ledger), 1)
        entry = json.loads(ledger[0])
        self.assertEqual((entry["run_id"], entry["step"], entry["status"]), ("abc123", "lightgbm", "trained"))
        self.assertEqual(entry["artifact_hash"], model["artifact_hash"])

    def test_running_status_is_not_logged_as_a_result(self):
        state = suite.SuiteState(None, self.root, run_id="run2")
        state.model("ppo", "running", "Training läuft.")
        self.assertFalse((self.root / "models" / "suite_ledger.jsonl").exists())

    def test_finish_copies_step_status_onto_bots(self):
        state = suite.SuiteState(None, self.root, run_id="run3")
        state.model("lightgbm", "trained", reason="ok")
        state.model("paper_live", "skipped", reason="Kein Lernverfahren.")
        state.finish("complete", "fertig", {"run_id": "run3"})
        data = json.loads((self.root / "models" / "train_all_state.json").read_text(encoding="utf-8"))
        by_key = {row["key"]: row for row in data["bots"]}
        self.assertEqual(by_key["lightgbm"]["training_status"], "trained")
        self.assertEqual(by_key["paper_live"]["training_status"], "not_in_suite")
        self.assertEqual(data["status"], "complete")
        self.assertEqual(data["summary"]["run_id"], "run3")


class LockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_second_live_run_is_refused_and_release_reopens(self):
        first = suite.acquire_run_lock(self.root, "run-a")
        self.assertTrue(first["acquired"])
        second = suite.acquire_run_lock(self.root, "run-b")
        self.assertFalse(second["acquired"])
        self.assertEqual(second["holder"], "run-a")
        self.assertTrue(suite.release_run_lock(self.root, "run-a"))
        self.assertTrue(suite.acquire_run_lock(self.root, "run-b")["acquired"])
        suite.release_run_lock(self.root, "run-b")

    def test_stale_lock_from_a_dead_process_is_replaced(self):
        path = self.root / "models" / "train_all.lock"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"run_id": "dead", "pid": 999_999}), encoding="utf-8")
        self.assertTrue(suite._pid_alive(os.getpid()))
        result = suite.acquire_run_lock(self.root, "run-c")
        self.assertTrue(result["acquired"])

    def test_train_all_models_refuses_a_second_run_without_writing_state(self):
        suite.acquire_run_lock(self.root, "holder")
        result = suite.train_all_models(self.root, steps=("lightgbm",))
        self.assertEqual(result["status"], "error")
        self.assertFalse(result["lock"])
        self.assertIn("läuft bereits", result["error"])
        self.assertFalse((self.root / "models" / "train_all_state.json").exists())
        suite.release_run_lock(self.root, "holder")

    def test_unknown_steps_fail_before_any_run(self):
        with self.assertRaises(ValueError):
            suite.train_all_models(self.root, steps=("nope",))
        self.assertFalse((self.root / "models" / "train_all_state.json").exists())


if __name__ == "__main__":
    unittest.main()
