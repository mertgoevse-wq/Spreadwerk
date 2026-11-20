import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import ensemble_benchmark as tool  # noqa: E402
from paper_ensemble import EnsembleConfig  # noqa: E402


class EnsembleBenchmarkToolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_missing_input_never_invents_a_comparison(self):
        payload = tool.run(self.root / "missing.jsonl", roundtrip_cost_bps=20,
                           output=self.root / "out.json")
        self.assertEqual(payload["status"], "insufficient_evidence")
        self.assertEqual(payload["evidence_gaps"], ["no_samples"])
        self.assertFalse(payload["promotion_allowed"])

    def test_samples_are_compared_on_the_same_cost_and_windows(self):
        rows = [
            {"decision_at": "2026-01-01T00:00:00+00:00", "outcome_at": "2026-01-02T00:00:00+00:00",
             "signals": {"lightgbm": {"direction": "up", "confidence": 0.9},
                         "lstm": {"direction": "up", "confidence": 0.8},
                         "ppo": {"direction": "up", "confidence": 0.7},
                         "finbert": {"direction": "down", "confidence": 0.6}},
             "forward_return": 0.02, "risk_allowed": True},
            {"decision_at": "2026-01-02T00:00:00+00:00", "outcome_at": "2026-01-03T00:00:00+00:00",
             "signals": {"lightgbm": {"direction": "down", "confidence": 0.9},
                         "lstm": {"direction": "down", "confidence": 0.8},
                         "ppo": {"direction": "down", "confidence": 0.7},
                         "finbert": {"direction": "up", "confidence": 0.6}},
             "forward_return": -0.01, "risk_allowed": True},
        ]
        source = self.root / "samples.jsonl"
        source.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        payload = tool.run(source, roundtrip_cost_bps=100, output=self.root / "out.json",
                           config=EnsembleConfig(min_samples=1, min_trades=1, min_model_observations=1))
        self.assertEqual(payload["samples"], 2)
        self.assertEqual(payload["ensemble"]["trade_count"], 1)
        self.assertAlmostEqual(payload["ensemble"]["net_return_sum"], 0.01)
        self.assertEqual(payload["cash"]["net_return_sum"], 0.0)

    def test_broken_line_names_its_number(self):
        source = self.root / "bad.jsonl"
        source.write_text('{"decision_at": "2026-01-01T00:00:00+00:00"}\n', encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            tool.load_samples(source)
        self.assertIn("Zeile 1", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
