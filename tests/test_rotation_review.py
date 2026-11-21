from __future__ import annotations

import unittest
from datetime import UTC, datetime

from model_features import Bar
from rotation_review import review, rotation_path

START = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp())


def series(days=600, drift=0.001, start_price=100.0, volume=1_000_000):
    bars, price = [], start_price
    for index in range(days):
        close = price * (1 + drift + 0.002 * ((index * 7) % 5 - 2) / 2)
        bars.append(Bar(START + index * 86_400, START + (index + 1) * 86_400,
                        price, max(price, close), min(price, close), close, volume))
        price = close
    return bars


def dataset(count=10, days=600):
    return {f"S{index:02d}": (series(days=days, drift=0.0005 + index * 0.0004,
                                     start_price=50 + index * 10), {})
            for index in range(count)}


class PathTests(unittest.TestCase):
    def test_rotation_buys_the_strongest_and_reports_capacity(self):
        data = dataset()
        result = rotation_path(data, top=3, lookback=120, rebalance=21, cost_bps=10)
        self.assertIsNotNone(result)
        self.assertGreater(result["policy"]["periods"], 10)
        self.assertTrue(result["rows"][0]["chosen"])
        self.assertIsNotNone(result["capacity"]["min_eur"])
        self.assertIn("equal_weight", result["policy"])

    def test_higher_costs_cannot_improve_the_same_path(self):
        data = dataset()
        cheap = rotation_path(data, cost_bps=10)
        expensive = rotation_path(data, cost_bps=60)
        self.assertLessEqual(expensive["policy"]["total_pct"], cheap["policy"]["total_pct"])

    def test_too_few_symbols_return_none(self):
        self.assertIsNone(rotation_path(dataset(count=3), top=5))


class ReviewTests(unittest.TestCase):
    def test_review_contains_cost_ladder_and_holdout(self):
        result = review(dataset(), top=3)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(sorted(result["cost_ladder"]),
                         ["10bp", "20bp", "30bp", "60bp"])
        self.assertIn("holdout", result)
        self.assertIn("selection", result)
        self.assertIn("passes", result["verdict"])
        self.assertEqual(result["mode"], "PAPER_ONLY")
        self.assertFalse(result["universe"]["symbols_with_bars"] < 10)

    def test_insufficient_data_is_named(self):
        result = review(dataset(count=3), top=5)
        self.assertEqual(result["status"], "insufficient_data")


if __name__ == "__main__":
    unittest.main()
