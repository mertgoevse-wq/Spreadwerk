"""The last fold must never influence selection or qualification.

The test builds one synthetic world market, runs the world backtest, then
multiplies every holdout bar by three.  Selection metrics, P(Edge), FDR and
qualification have to stay bit-for-bit identical; only the separate holdout
check may change.
"""
from __future__ import annotations

import unittest
from datetime import UTC, datetime

from global_markets import RULES
from model_features import Bar
from tools.global_backtest import evaluate_markets, holdout_check

START = int(datetime(2023, 1, 2, tzinfo=UTC).timestamp())


def make_bars(days=500):
    bars, price = [], 100.0
    for index in range(days):
        drift = 0.0012 if index % 90 < 60 else -0.0008
        wave = 0.004 * ((index * 37) % 11 - 5) / 5
        open_ = price
        close = max(1.0, price * (1 + drift + wave))
        bars.append(Bar(START + index * 86_400, START + (index + 1) * 86_400,
                        open_, max(open_, close) * 1.003,
                        min(open_, close) * 0.997, close, 10_000))
        price = close
    return bars


class FakeWorld:
    def __init__(self, bars):
        self._bars = bars

    def dataset(self, min_bars=400):
        return {"TEST": (self._bars, dict(RULES))} if len(self._bars) >= min_bars else {}


class HoldoutIsolationTests(unittest.TestCase):
    def setUp(self):
        self.bars = make_bars()
        rows, failures, _correction = evaluate_markets(FakeWorld(self.bars), folds=3,
                                                       min_bars=250)
        self.assertEqual(failures, {})
        self.assertEqual(len(rows), 1)
        self.row = rows[0]
        self.first = self.row["selection"]["holdout_from_bar"]

    def test_holdout_change_cannot_change_qualification(self):
        altered = list(self.bars)
        for index in range(self.first, len(altered)):
            bar = altered[index]
            altered[index] = Bar(bar.start, bar.end, bar.open * 3, bar.high * 3,
                                 bar.low * 3, bar.close * 3, bar.volume)
        rows, failures, _correction = evaluate_markets(FakeWorld(altered), folds=3,
                                                       min_bars=250)
        self.assertEqual(failures, {})
        changed = rows[0]
        self.assertEqual(self.row["qualified"], changed["qualified"])
        self.assertEqual(self.row["best"], changed["best"])
        self.assertEqual(self.row["families"], changed["families"])
        self.assertEqual(self.row["selection"], changed["selection"])
        self.assertEqual(self.row["q_value"], changed["q_value"])
        self.assertEqual(self.row["watchlist"], changed["watchlist"])

    def test_holdout_check_really_reads_the_last_fold(self):
        altered = list(self.bars)
        shock = len(altered) - 1
        bar = altered[shock]
        altered[shock] = Bar(bar.start, bar.end, bar.open, bar.high,
                             bar.low * 0.5, bar.close * 0.5, bar.volume)
        family = self.row["best"]["family"]
        before = holdout_check(self.bars, family, self.first)
        after = holdout_check(altered, family, self.first)
        self.assertIsNotNone(before)
        self.assertIsNotNone(after)
        self.assertEqual(before["family"], family)
        self.assertNotEqual(before["passive_eur"], after["passive_eur"])

    def test_best_metrics_cover_selection_folds_only(self):
        best = self.row["best"]
        self.assertEqual(best["folds"], 2)
        self.assertEqual(self.row["selection"]["folds"], 2)
        for family in self.row["families"]:
            self.assertEqual(family["folds"], 2)
            self.assertLessEqual(family["positive_folds"], 2)
            self.assertLessEqual(family["beats_passive_folds"], 2)


if __name__ == "__main__":
    unittest.main()
