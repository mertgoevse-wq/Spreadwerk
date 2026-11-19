import json
import tempfile
import unittest
from pathlib import Path

from bot_network import Council


class FakeRouter:
    def __init__(self, verdicts=None, fail=()):
        self.verdicts = verdicts or {}
        self.fail = set(fail)
        self.calls = []

    def review(self, payload, task="research_analyst", **kwargs):
        self.calls.append(task)
        if task in self.fail:
            raise RuntimeError("provider down")
        return {"provider": "fake-free", "model": task,
                "data": {"verdict": self.verdicts.get(task, "KEEP_PAPER"),
                         "summary": f"{task} ok", "next_experiment": "mehr Daten"}}

    def order(self, *args, **kwargs):
        raise AssertionError("Der Rat darf niemals Orders ausführen.")


class CouncilTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = Path(self.tmp.name) / "bus.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_four_roles_majority_and_jsonl_bus(self):
        router = FakeRouter({"research_analyst": "KEEP_PAPER", "ml_trainer": "TUNE_FEATURES",
                             "diagnostics": "LOWER_RISK", "fast_analysis": "KEEP_PAPER"})
        result = Council(router, self.bus).deliberate({"report": {"qualified": 0}})
        self.assertEqual(len(result["messages"]), 4)
        self.assertEqual(result["votes"]["KEEP_PAPER"], 2)
        self.assertEqual(result["consensus"], "KEEP_PAPER")
        self.assertFalse(result["order_permission"])
        self.assertTrue(result["paper_only"])
        self.assertEqual(len(router.calls), 4)
        saved = json.loads(self.bus.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(saved["consensus"], "KEEP_PAPER")

    def test_provider_failure_does_not_block_and_requires_two_votes(self):
        router = FakeRouter(fail={"diagnostics"})
        result = Council(router, self.bus).deliberate({})
        self.assertFalse(result["messages"][1]["ok"])
        self.assertEqual(result["votes"]["KEEP_PAPER"], 3)
        self.assertEqual(result["consensus"], "KEEP_PAPER")

    def test_invalid_verdict_is_rejected_per_role(self):
        class Bad(FakeRouter):
            def review(self, payload, task="research_analyst", **kwargs):
                return {"data": {"verdict": "BUY_NOW", "summary": "x", "next_experiment": "y"}}
        result = Council(Bad(), self.bus).deliberate({})
        self.assertTrue(all(not m["ok"] for m in result["messages"]))
        self.assertIsNone(result["consensus"])


if __name__ == "__main__":
    unittest.main()
