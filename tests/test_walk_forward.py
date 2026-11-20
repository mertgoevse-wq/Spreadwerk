import math
import unittest
from types import SimpleNamespace

import walk_forward


def bars_from(closes):
    return [SimpleNamespace(open=value * 0.999, high=value * 1.004, low=value * 0.996,
                            close=value, start=index, end=index + 1)
            for index, value in enumerate(closes)]


class SimulateTest(unittest.TestCase):
    def test_costs_reduce_the_ending_equity(self):
        bars = bars_from([100, 101, 102, 103, 104, 105])
        free = walk_forward.simulate(bars, {1: "BUY", 4: "SELL"}, 1, 5, walk_forward.Costs(0, 0))
        costly = walk_forward.simulate(bars, {1: "BUY", 4: "SELL"}, 1, 5, walk_forward.Costs(50, 25))
        self.assertGreater(free["ending_eur"], costly["ending_eur"])
        self.assertGreater(free["ending_eur"], 25)
        self.assertEqual(free["round_trips"], 1)
        self.assertFalse(free["open_position"])

    def test_bad_window_and_prices_are_rejected(self):
        bars = bars_from([100, 101, 102])
        with self.assertRaises(ValueError):
            walk_forward.simulate(bars, {}, 0, 1, walk_forward.Costs())
        bad = bars_from([100, 101, 0])
        with self.assertRaises(ValueError):
            walk_forward.simulate(bad, {}, 1, 2, walk_forward.Costs())


class EvaluateTest(unittest.TestCase):
    def setUp(self):
        # Long steady uptrend with mild pullbacks: every trend family can trade.
        self.closes = [100 * math.exp(0.0025 * index + 0.02 * math.sin(index / 3)) for index in range(320)]
        self.bars = bars_from(self.closes)

    def test_market_report_is_paper_only_and_orders_nothing(self):
        report = walk_forward.evaluate_market("TEST", self.bars, folds=3, warmup=80)
        self.assertTrue(report["paper_only"])
        self.assertEqual(report["orders"], 0)
        self.assertEqual(report["bars"], 320)
        self.assertTrue(report["families"])
        self.assertIn("accepted", report["correlation"])
        for family in report["families"]:
            if "reason" in family:
                # Families needing orderbook fields are reported, never faked.
                self.assertFalse(family["qualified"])
                continue
            self.assertGreaterEqual(family["kill_line_pct"], 5.0)
            self.assertIn("passed", family["neighbor"])

    def test_triple_barrier_sample_is_recorded_per_fold(self):
        result = walk_forward.evaluate_family(self.bars, "momentum", folds=3, warmup=80)
        self.assertEqual(len(result["folds"]), 3)
        self.assertGreaterEqual(result["barrier_entries"], 0)
        self.assertGreaterEqual(result["barrier_targets"], 0)

    def test_unknown_family_and_short_series_are_rejected(self):
        with self.assertRaises(ValueError):
            walk_forward.evaluate_family(self.bars, "gibtsnicht")
        with self.assertRaises(ValueError):
            walk_forward.evaluate_family(self.bars[:100], "momentum", folds=3, warmup=80)


if __name__ == "__main__":
    unittest.main()
