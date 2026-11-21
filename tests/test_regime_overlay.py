from __future__ import annotations

import unittest
from math import sin

from tools.regime_overlay import DD_LIMIT, overlay


def monthly(pattern):
    return [0.01 + 0.002 * sin(index) for index in pattern]


class OverlayTests(unittest.TestCase):
    def test_calm_series_keeps_full_exposure(self):
        result = overlay([0.008] * 36)
        self.assertIsNotNone(result)
        self.assertGreater(result["average_scale"], 0.9)

    def test_volatile_series_is_scaled_down_and_drawdown_stops(self):
        values = [0.01] * 12 + [-0.09, 0.06, -0.08, 0.05] * 8
        result = overlay(values)
        self.assertIsNotNone(result)
        self.assertLess(result["average_scale"], 1.0)
        self.assertGreater(result["cash_months"], 0)
        self.assertLess(result["overlay"]["max_drawdown_pct"],
                        result["base"]["max_drawdown_pct"] + 1.0)
        self.assertGreaterEqual(result["overlay"]["max_drawdown_pct"], 0.0)
        self.assertLessEqual(DD_LIMIT, 0.2)

    def test_scale_is_causal(self):
        values = monthly(range(60))
        before = overlay(values)
        altered = list(values)
        altered[-1] = 0.5
        after = overlay(altered)
        self.assertEqual(before["rows"][:-1], after["rows"][:-1])

    def test_turnover_cost_is_charged(self):
        result = overlay([0.02] * 18 + [-0.12, 0.02] * 6)
        self.assertGreater(result["turnover_cost_pct"], 0.0)


if __name__ == "__main__":
    unittest.main()
