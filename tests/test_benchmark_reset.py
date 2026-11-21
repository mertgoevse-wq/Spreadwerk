from __future__ import annotations

import unittest

from benchmark_reset import beta, compare, monthly_rows, reset


def report(months=84):
    rows = []
    for index in range(months):
        passive = 0.01 if index % 3 else -0.004
        rows.append({"month": f"2020-{index % 12 + 1:02d}",
                     "strategy": 0.5 * passive, "passive": passive})
    return {"portfolio": {"monthly": rows}}


class HelperTests(unittest.TestCase):
    def test_beta_recovers_half_exposure(self):
        passive = [0.01, -0.02, 0.03, -0.01, 0.02, -0.03]
        policy = [0.5 * value for value in passive]
        self.assertAlmostEqual(beta(policy, passive), 0.5, places=9)

    def test_monthly_rows_skip_broken_entries(self):
        payload = {"monthly": [{"month": "2020-01", "strategy": 0.1, "passive": 0.2},
                               {"month": "2020-02", "strategy": None, "passive": 0.2}]}
        self.assertEqual(len(monthly_rows(payload)), 1)


class ResetTests(unittest.TestCase):
    def test_half_exposure_is_not_called_alpha(self):
        payload = reset(report())
        self.assertEqual(payload["status"], "ok")
        full = payload["horizons"]["all"]
        self.assertAlmostEqual(full["beta"], 0.5, places=4)
        self.assertAlmostEqual(full["vol_scale"], 0.5, places=4)
        self.assertLess(full["excess_vs_same_beta_pct"], 0.0001)
        self.assertFalse(payload["verdict"]["beats_same_beta"])
        self.assertFalse(payload["verdict"]["passes"])

    def test_horizons_are_sliced_not_rescaled(self):
        payload = reset(report())
        self.assertEqual(payload["horizons"]["1y"]["months"], 12)
        self.assertEqual(payload["horizons"]["3y"]["months"], 36)
        self.assertEqual(payload["horizons"]["5y"]["months"], 60)
        self.assertEqual(payload["horizons"]["all"]["months"], 84)

    def test_a_policy_above_its_exposure_can_pass(self):
        rows = [{"month": f"2024-{index % 12 + 1:02d}", "strategy": 0.012,
                 "passive": 0.01} for index in range(36)]
        payload = reset({"portfolio": {"monthly": rows}})
        self.assertTrue(payload["verdict"]["beats_passive"])

    def test_too_few_months_return_insufficient_data(self):
        payload = reset({"portfolio": {"monthly": [{"month": "2024-01",
                                                    "strategy": 0.0, "passive": 0.0}]}})
        self.assertEqual(payload["status"], "insufficient_data")

    def test_compare_needs_a_minimum_window(self):
        rows = [{"strategy": 0.0, "passive": 0.0} for _ in range(6)]
        self.assertIsNone(compare(rows))


if __name__ == "__main__":
    unittest.main()
