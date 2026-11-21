import math
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import walk_forward
from model_features import BUY, SELL, Bar
from model_portfolio import Risk, replay


def bars_from(closes):
    return [SimpleNamespace(open=value * 0.999, high=value * 1.004, low=value * 0.996,
                            close=value, start=index, end=index + 1)
            for index, value in enumerate(closes)]


class SimulateTest(unittest.TestCase):
    def test_costs_reduce_the_ending_equity(self):
        bars = bars_from([100, 101, 102, 103, 104, 105])
        free = walk_forward.simulate(bars, {1: BUY, 4: SELL}, 1, 5, walk_forward.Costs(0, 0))
        costly = walk_forward.simulate(bars, {1: BUY, 4: SELL}, 1, 5, walk_forward.Costs(50, 25))
        self.assertGreater(free["ending_eur"], costly["ending_eur"])
        self.assertGreater(free["ending_eur"], 25)
        self.assertEqual(free["round_trips"], 1)
        self.assertFalse(free["open_position"])

    def test_delegates_to_the_shared_portfolio_engine(self):
        bars = bars_from([100 * math.exp(0.003 * index) for index in range(120)])
        signals = {90: BUY, 110: SELL}
        for costs in (walk_forward.Costs(0, 0), walk_forward.Costs(10, 5)):
            with self.subTest(costs=costs):
                direct = walk_forward.simulate(bars, signals, 80, 119, costs)
                shared = replay(
                    bars, signals, 80, 119, walk_forward.RULES,
                    Risk(fee_bps=costs.fee_bps, slippage_bps=costs.slippage_bps,
                         max_position=1.0, close_stop=1.0, drawdown_limit=1.0),
                )
                self.assertAlmostEqual(direct["ending_eur"], shared["ending_eur"], places=5)
                self.assertEqual(direct["round_trips"], shared["round_trips"])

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

    def test_a_target_touch_is_counted_as_a_success(self):
        bars = [Bar(i, i + 1, 100, 100, 100, 100, 1_000) for i in range(30)]
        bars[1] = Bar(1, 2, 100, 104, 99, 103, 1_000)
        result = walk_forward.barrier_sample(bars, {0: BUY}, 0, 29)
        self.assertEqual(result["entries"], 1)
        self.assertEqual(result["targets"], 1)
        self.assertEqual(result["hit_rate_pct"], 100.0)

    def test_barriers_only_use_buy_signals_with_full_horizon_in_fold(self):
        result = walk_forward.barrier_sample(self.bars, {10: BUY, 11: SELL, 29: BUY}, 5, 30)
        self.assertEqual(result["entries"], 1)

    def test_basket_uses_preselected_participants_even_when_holdout_turns_negative(self):
        def actions(bars):
            return {i: (BUY if i % 10 == 0 else SELL) for i in range(1, len(bars)) if i % 10 < 2}

        # Repeated gains during both selection windows, losses after the cutoff.
        closes = [104 if i % 10 else 100 for i in range(200)]
        closes += [99 if i % 10 else 100 for i in range(60)]
        fixtures = {"X/EUR": (bars_from(closes), walk_forward.RULES)}
        with patch.dict(walk_forward.SIGNALS, dict.fromkeys(
                ("momentum", "mean_reversion", "breakout", "rsi_reversion",
                 "rsi_trend", "bollinger", "macd"), actions)):
            result = walk_forward.evaluate_basket(fixtures, budget=100, cutoff=200, end=260, interval=1)
        self.assertEqual(result["cash_eur"], 90)
        self.assertEqual(len(result["allocations"]), 1)
        self.assertLess(result["outcomes"]["base"]["ending_eur"], 100)
        self.assertLess(result["outcomes"]["stress"]["ending_eur"], result["outcomes"]["base"]["ending_eur"])

    def test_unknown_family_and_short_series_are_rejected(self):
        with self.assertRaises(ValueError):
            walk_forward.evaluate_family(self.bars, "gibtsnicht")
        with self.assertRaises(ValueError):
            walk_forward.evaluate_family(self.bars[:100], "momentum", folds=3, warmup=80)


if __name__ == "__main__":
    unittest.main()
