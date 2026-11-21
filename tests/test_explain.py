from __future__ import annotations

import unittest

from explain import decision, explain
from model_features import BUY, HOLD, Bar
from walk_forward import Costs

UP = {"trend": "up", "volatility": "normal", "size_multiplier": 1.0}
DOWN = {"trend": "down", "volatility": "normal", "size_multiplier": 0.5}


class DecisionTests(unittest.TestCase):
    def test_allowed_entry_has_no_blocker(self):
        result = decision(BUY, UP, Costs(10, 5))
        self.assertEqual(result["action"], "BUY")
        self.assertEqual(result["blocked_by"], [])
        self.assertEqual(result["orders"], 0)

    def test_downtrend_blocks_a_buy(self):
        result = decision(BUY, DOWN, Costs(10, 5))
        self.assertEqual(result["action"], "HOLD")
        self.assertIn("regime_down", result["blocked_by"])
        self.assertTrue(result["reasons"])

    def test_costs_above_the_target_block(self):
        result = decision(BUY, UP, Costs(200, 100))
        self.assertIn("kosten_ueber_ziel", result["blocked_by"])
        self.assertLess(result["net_target_bps"], 0)

    def test_meta_gate_below_threshold_blocks(self):
        result = decision(BUY, UP, Costs(10, 5), gate_probability=0.40)
        self.assertIn("meta_gate", result["blocked_by"])

    def test_no_signal_is_explained(self):
        result = decision(HOLD, UP, Costs(10, 5))
        self.assertIn("kein_einstiegssignal", result["blocked_by"])


class SeriesTests(unittest.TestCase):
    def test_short_series_is_a_warmup_not_a_signal(self):
        bars = [Bar(index, index + 1, 10, 10, 10, 10, 1) for index in range(10)]
        result = explain(bars, "momentum")
        self.assertEqual(result["blocked_by"], ["warmup"])

    def test_unknown_family_is_rejected(self):
        with self.assertRaises(ValueError):
            explain([], "nope")


if __name__ == "__main__":
    unittest.main()
