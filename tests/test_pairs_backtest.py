from __future__ import annotations

import math
import unittest
from datetime import UTC, datetime

from model_features import Bar
from pairs_backtest import (align, candidate_pairs, formation_correlation,
                            review, walk_forward_pair)

START = int(datetime(2018, 1, 1, tzinfo=UTC).timestamp())


def _uniform(seed, count):
    state, out = seed, []
    for _ in range(count):
        state = (1_103_515_245 * state + 12_345) % (2 ** 31)
        out.append(state / 2 ** 31)
    return out


def cointegrated_bars(count=1_100, seed=7):
    level, first, second = 100.0, [], []
    noise = 0.0
    for draw in _uniform(seed, count):
        level *= 1 + 0.0002 + 0.01 * (draw - 0.5)
        noise = 0.4 * noise + 0.004 * (draw - 0.5)
        first.append(level)
        second.append(level * math.exp(0.1 + noise))
    return (_bars(first), _bars(second))


def _bars(closes):
    return [Bar(START + index * 86_400, START + (index + 1) * 86_400,
                close, close * 1.002, close * 0.998, close, 1_000_000)
            for index, close in enumerate(closes)]


class AlignmentTests(unittest.TestCase):
    def test_align_uses_the_intersection_only(self):
        left = _bars([10, 11, 12])[:2]
        right = _bars([20, 21, 22])[1:]
        days, first, second = align(left, right)
        self.assertEqual(len(days), 1)
        self.assertEqual(first[0].close, 11)


class WalkForwardTests(unittest.TestCase):
    def test_cointegrated_pair_produces_trades_and_charges_costs(self):
        first, second = cointegrated_bars()
        result = walk_forward_pair(first, second, costs_bps=20)
        self.assertIsNotNone(result)
        self.assertGreater(result["cointegrated_blocks"], 0)
        if result["trades"]:
            self.assertLess(result["metrics"]["total_pct"],
                            sum(row["gross_pct"] for row in result["rows"]))
            self.assertTrue(all(row["net_pct"] <= row["gross_pct"] for row in result["rows"]))
            self.assertEqual(result["metrics"]["trades"], len(result["rows"]))

    def test_short_leg_pays_borrow_cost_and_zero_borrow_is_only_a_sensitivity(self):
        first, second = cointegrated_bars()
        free = walk_forward_pair(first, second, costs_bps=20, borrow_bps=0)
        charged = walk_forward_pair(first, second, costs_bps=20, borrow_bps=500)
        self.assertIsNotNone(free)
        self.assertIsNotNone(charged)
        self.assertEqual(len(free["rows"]), len(charged["rows"]))
        if charged["rows"]:
            for free_row, charged_row in zip(free["rows"], charged["rows"]):
                self.assertEqual(free_row["gross_pct"], charged_row["gross_pct"])
                self.assertGreater(charged_row["borrow_pct"], 0)
                self.assertLess(charged_row["net_pct"], free_row["net_pct"])
                self.assertLessEqual(charged_row["net_pct"], charged_row["gross_pct"])
            self.assertGreater(charged["metrics"]["borrow_pct_total"], 0)
            self.assertAlmostEqual(charged["metrics"]["borrow_pct_total"],
                                   sum(row["borrow_pct"] for row in charged["rows"]),
                                   places=4)

    def test_borrow_is_reported_in_the_review_parameters(self):
        first, second = cointegrated_bars()
        other = cointegrated_bars(count=1_100, seed=11)[0]
        data = {"NVDA": (first, {}), "AAPL": (second, {}), "MSFT": (other, {})}
        result = review(data, costs_bps=20, borrow_bps=300, per_category=2)
        self.assertEqual(result["params"]["short_borrow_bps_per_year"], 300)
        self.assertEqual(result["mode"], "PAPER_ONLY")
        self.assertIn("Borrow", " ".join(result["note"].split()))

    def test_too_short_a_series_returns_none(self):
        first, second = cointegrated_bars(count=200)
        self.assertIsNone(walk_forward_pair(first, second))

    def test_formation_correlation_does_not_read_past_the_formation(self):
        first, second = cointegrated_bars()
        baseline = formation_correlation(first, second)
        altered = list(second)
        for index in range(600, len(altered)):
            bar = altered[index]
            altered[index] = Bar(bar.start, bar.end, bar.open * 3, bar.high * 3,
                                 bar.low * 3, bar.close * 3, bar.volume)
        self.assertEqual(baseline, formation_correlation(first, altered))


class CandidateTests(unittest.TestCase):
    def test_candidates_are_selected_per_category_with_formation_data(self):
        first, second = cointegrated_bars()
        other = cointegrated_bars(count=1_100, seed=11)[0]
        # Real catalog symbols: NVDA and AAPL share the US-equity category.
        data = {"NVDA": (first, {}), "AAPL": (second, {}), "MSFT": (other, {})}
        result = candidate_pairs(data, per_category=2)
        # The helper reads the global catalog and keeps only known categories.
        self.assertTrue(result)
        self.assertTrue(all(row["category"] == "Aktien USA" for row in result))
        self.assertLessEqual(len(result), 2)
        self.assertTrue(all(row["first"] != row["second"] for row in result))


if __name__ == "__main__":
    unittest.main()
