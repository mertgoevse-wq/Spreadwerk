from __future__ import annotations

import unittest

from rotation_risk import (PREREGISTRATION_HASH, review, risk_path)
from tests.test_rotation_review import dataset


class RiskPathTests(unittest.TestCase):
    def test_exposure_is_capped_and_rows_carry_the_risk_state(self):
        result = risk_path(dataset(), top=3, lookback=120, rebalance=21)
        self.assertIsNotNone(result)
        self.assertGreater(result["policy"]["periods"], 10)
        self.assertGreaterEqual(result["average_exposure"], 0.0)
        self.assertLessEqual(max(row["exposure"] for row in result["rows"]), 1.0)
        self.assertGreaterEqual(min(row["exposure"] for row in result["rows"]), 0.0)
        self.assertIn("drawdown_before_pct", result["rows"][0])
        self.assertIn("vol_annual", result["rows"][0])

    def test_risk_review_has_the_same_cost_ladder_and_holdout(self):
        result = review(dataset(), top=3)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(sorted(result["cost_ladder"]),
                         ["10bp", "20bp", "30bp", "60bp"])
        self.assertIn("holdout", result)
        self.assertIn("selection", result)
        self.assertIn("passes", result["verdict"])
        self.assertTrue(result["preregistration"]["no_parameter_sweep"])
        self.assertEqual(result["preregistration"]["hash"], PREREGISTRATION_HASH)
        self.assertEqual(result["mode"], "PAPER_ONLY")

    def test_insufficient_data_is_named(self):
        result = review(dataset(count=3), top=5)
        self.assertEqual(result["status"], "insufficient_data")


if __name__ == "__main__":
    unittest.main()
