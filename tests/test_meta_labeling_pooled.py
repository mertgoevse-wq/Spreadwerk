from __future__ import annotations

import unittest
from datetime import UTC, datetime

from meta_labeling import pooled_gate, sweep_thresholds
from model_features import Bar
from walk_forward import Costs

START = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp())


def make_bars(days=900, drift=0.001, phase=0):
    bars, price = [], 100.0
    for index in range(days):
        open_ = price
        close = max(1.0, price * (1 + drift + 0.02 * (((index + phase) * 13) % 11 - 5) / 5))
        bars.append(Bar(START + index * 86_400, START + (index + 1) * 86_400,
                        open_, max(open_, close), min(open_, close), close, 10_000))
        price = close
    return bars


class PooledTests(unittest.TestCase):
    def test_pooled_gate_reports_or_refuses_honestly(self):
        dataset = {f"M{index}": (make_bars(drift=0.0005 + index * 0.0004, phase=index), {})
                   for index in range(4)}
        result = pooled_gate(dataset, "momentum", folds=3,
                             costs_by_symbol={symbol: Costs(10, 5) for symbol in dataset})
        self.assertEqual(result["family"], "momentum")
        self.assertIn(result["status"], ("ok", "insufficient_evidence"))
        if result["status"] == "insufficient_evidence":
            self.assertIsNone(result["base_ending_eur"])
        else:
            self.assertIsNotNone(result["base_ending_eur"])
            self.assertIsNotNone(result["gated_ending_eur"])

    def test_one_market_is_not_pooled(self):
        result = pooled_gate({"A": (make_bars(), {})}, "momentum")
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertIn("zwei", result["reason"])

    def test_unknown_family_is_rejected(self):
        with self.assertRaises(ValueError):
            pooled_gate({"A": (make_bars(), {}), "B": (make_bars(), {})}, "unknown")


class SweepTests(unittest.TestCase):
    def test_sweep_lists_every_threshold(self):
        result = sweep_thresholds(make_bars(), "momentum",
                                  thresholds=(0.45, 0.55, 0.65), folds=3)
        self.assertEqual([row["threshold"] for row in result["thresholds"]],
                         [0.45, 0.55, 0.65])
        self.assertTrue(all("status" in row for row in result["thresholds"]))


if __name__ == "__main__":
    unittest.main()
