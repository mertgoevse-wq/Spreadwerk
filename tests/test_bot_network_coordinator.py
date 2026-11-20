import json
import tempfile
import unittest
from pathlib import Path

from bot_network import Council


class FakeRouter:
    def __init__(self):
        self.calls = []

    def review(self, payload, task="research_analyst", **kwargs):
        self.calls.append((task, payload))
        return {"provider": "fake", "model": task,
                "data": {"verdict": "KEEP_PAPER", "summary": "ok", "next_experiment": "mehr Daten"}}


class FakeCoordinator:
    def __init__(self, plan=None, fail=False):
        self.plan_payload = plan or {
            "focus": "risk", "summary_de": "Risiko zuerst.", "risk_note": "Kill-Linie prüfen.",
            "roles": [{"name": "risk", "instruction": "Prüfe den maximalen Drawdown."}],
            "coordinator": "qwen3:4b", "order_permission": False, "paper_only": True,
        }
        self.fail = fail
        self.calls = 0

    def plan(self, payload):
        self.calls += 1
        if self.fail:
            raise RuntimeError("modell weg")
        return dict(self.plan_payload)


class CoordinatorCouncilTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = Path(self.tmp.name) / "bus.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_reaches_the_risk_role_and_is_recorded(self):
        router = FakeRouter()
        result = Council(router, self.bus, coordinator=FakeCoordinator()).deliberate({"x": 1})
        self.assertEqual(len(result["messages"]), 4)
        self.assertTrue(result["coordinator"]["ok"])
        self.assertEqual(result["plan"]["focus"], "risk")
        self.assertFalse(result["order_permission"])
        risk_prompt = [payload for task, payload in router.calls]
        self.assertEqual(len(risk_prompt), 4)
        saved = json.loads(self.bus.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(saved["plan"]["coordinator"], "qwen3:4b")
        self.assertFalse(saved["plan"]["order_permission"])

    def test_coordinator_failure_does_not_block_the_vote(self):
        result = Council(FakeRouter(), self.bus, coordinator=FakeCoordinator(fail=True)).deliberate({})
        self.assertFalse(result["coordinator"]["ok"])
        self.assertIsNone(result["plan"])
        self.assertEqual(result["votes"]["KEEP_PAPER"], 4)
        self.assertEqual(result["consensus"], "KEEP_PAPER")

    def test_probe_reports_every_role_without_orders(self):
        report = Council(FakeRouter(), self.bus, coordinator=FakeCoordinator()).probe()
        self.assertEqual(len(report["roles"]), 4)
        self.assertTrue(all(role["ok"] for role in report["roles"]))
        self.assertFalse(report["order_permission"])
        self.assertTrue(all("latency_ms" in role for role in report["roles"]))


if __name__ == "__main__":
    unittest.main()
