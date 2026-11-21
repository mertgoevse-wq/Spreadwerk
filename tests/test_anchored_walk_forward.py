"""Tests for the anchored world-market walk-forward.

The important property is causality: a later price must never change an earlier
month's selection or return.  The synthetic series is deliberately long enough
to pass the real warm-up and training windows.
"""
from __future__ import annotations

import unittest
from datetime import UTC, datetime
from math import cos, sin

from model_features import Bar
from tools.anchored_walk_forward import (month_key, month_points, select_family,
                                         selection_score, summarize_monthly,
                                         walk_market)


def make_bars(days=2_300, *, start=1_577_836_800):
    bars, price = [], 100.0
    for index in range(days):
        change = 0.0003 + 0.012 * sin(index / 17) + 0.004 * cos(index / 5)
        open_ = price
        close = max(1.0, price * (1 + change))
        bars.append(Bar(start + index * 86_400, start + (index + 1) * 86_400,
                        open_, max(open_, close) * 1.002,
                        min(open_, close) * 0.998, close, 1_000))
        price = close
    return bars


class MonthPointTests(unittest.TestCase):
    def test_last_bar_of_each_month_wins(self):
        start = 1_704_067_200  # 2024-01-01
        bars = [Bar(start + day * 86_400, start + (day + 1) * 86_400,
                    10, 11, 9, 10, 1) for day in (1, 30, 31, 58)]
        points = month_points(bars)
        self.assertEqual([key for key, _index in points], ["2024-01", "2024-02"])
        self.assertEqual(points[0][1], 1)
        self.assertEqual(points[1][1], 3)

    def test_month_key_is_utc(self):
        stamp = datetime(2024, 3, 1, 0, 30, tzinfo=UTC).timestamp()
        self.assertEqual(month_key(stamp), "2024-03")


class SelectionTests(unittest.TestCase):
    def test_higher_risk_adjusted_curve_wins(self):
        def curve(drift):
            value, out = 1.0, []
            for index in range(700):
                value *= 1 + drift + (0.0008 if index % 2 else -0.0008)
                out.append(value)
            return out
        self.assertGreater(selection_score(curve(0.0006), 600),
                           selection_score(curve(0.0001), 600))

    def test_flat_or_negative_history_is_not_selected(self):
        self.assertIsNone(selection_score([1.0] * 700, 600))
        self.assertIsNone(selection_score([2.0 - 0.001 * index for index in range(700)], 600))

    def test_family_needs_real_entries(self):
        curves = {"momentum": [1 + 0.001 * index for index in range(700)]}
        self.assertIsNone(select_family(curves, {"momentum": []}, 600, 860))
        self.assertEqual(select_family(curves, {"momentum": [700, 720, 740]}, 600, 860),
                         "momentum")


class WalkTests(unittest.TestCase):
    def test_walk_is_causal_and_monthly(self):
        bars = make_bars()
        families = ("momentum", "mean_reversion")
        rows, _fixed = walk_market(bars, families=families)
        self.assertGreater(len(rows), 12)
        self.assertEqual(len({row["month"] for row in rows}), len(rows))
        self.assertEqual([row["month"] for row in rows],
                         sorted(row["month"] for row in rows))
        cutoff = 1_800
        altered = list(bars)
        for index in range(cutoff, len(altered)):
            bar = altered[index]
            altered[index] = Bar(bar.start, bar.end, bar.open * 3, bar.high * 3,
                                 bar.low * 3, bar.close * 3, bar.volume)
        later, _ = walk_market(altered, families=families)
        boundary = month_key(bars[cutoff].start)
        before = [row for row in rows if row["month"] < boundary]
        before_later = [row for row in later if row["month"] < boundary]
        self.assertTrue(before)
        self.assertEqual(before, before_later)


class SummaryTests(unittest.TestCase):
    def test_compounds_and_draws_down(self):
        summary = summarize_monthly([("2024-01", 0.10), ("2024-02", -0.10)])
        self.assertAlmostEqual(summary["total_pct"], -1.0, places=6)
        self.assertAlmostEqual(summary["max_drawdown_pct"], 10.0, places=6)
        self.assertEqual(summary["months"], 2)
        self.assertIsNone(summary["probability_positive"])


if __name__ == "__main__":
    unittest.main()
