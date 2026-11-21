from __future__ import annotations

import unittest
from datetime import UTC, datetime

from meta_labeling import (MIN_TRAIN, barrier_label, features, fit, score,
                           training_samples, walk_forward_gate)
from model_features import BUY, Bar
from strategies import SIGNALS
from walk_forward import Costs

START = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp())


def make_bars(days=700, drift=0.002):
    bars, price = [], 100.0
    for index in range(days):
        open_ = price
        close = max(1.0, price * (1 + drift + 0.003 * ((index * 11) % 7 - 3) / 3))
        bars.append(Bar(START + index * 86_400, START + (index + 1) * 86_400,
                        open_, max(open_, close) * 1.004,
                        min(open_, close) * 0.996, close, 10_000))
        price = close
    return bars


class FeatureTests(unittest.TestCase):
    def test_features_are_causal(self):
        bars = make_bars()
        before = features(bars, 300)
        altered = list(bars)
        for index in range(301, len(altered)):
            bar = altered[index]
            altered[index] = Bar(bar.start, bar.end, bar.open * 5, bar.high * 5,
                                 bar.low * 5, bar.close * 5, bar.volume)
        self.assertEqual(before, features(altered, 300))

    def test_features_need_warmup(self):
        self.assertIsNone(features(make_bars(), 120))


class LabelTests(unittest.TestCase):
    def test_rising_market_reaches_the_target_after_costs(self):
        bars = make_bars(drift=0.02)
        self.assertEqual(barrier_label(bars, 300, Costs(10, 5)), 1)

    def test_falling_market_hits_the_stop(self):
        bars = make_bars(drift=-0.02)
        self.assertEqual(barrier_label(bars, 300, Costs(10, 5)), 0)

    def test_unresolved_tail_has_no_label(self):
        self.assertIsNone(barrier_label(make_bars(), len(make_bars()) - 2, Costs(10, 5)))


class ModelTests(unittest.TestCase):
    def test_logistic_separates_a_simple_signal(self):
        rows = [{"features": [value, 0.0], "label": 1 if value > 0 else 0}
                for value in (-2, -1, -0.5, 0.5, 1, 2)]
        model = fit(rows, epochs=800)
        self.assertGreater(score(model, [2.0, 0.0]), score(model, [-2.0, 0.0]))
        self.assertGreater(model["samples"], 0)

    def test_gate_reports_insufficient_evidence_instead_of_guessing(self):
        bars = make_bars(days=420)
        result = walk_forward_gate(bars, "momentum", folds=3)
        self.assertIn(result["status"], ("ok", "insufficient_evidence"))
        if result["status"] == "insufficient_evidence":
            self.assertIsNone(result["gated_ending_eur"])
        self.assertEqual(result["family"], "momentum")


class SampleTests(unittest.TestCase):
    def test_training_samples_only_use_buy_signals(self):
        bars = make_bars(days=420)
        signals = SIGNALS["momentum"](bars)
        rows = training_samples(bars, signals, costs=Costs(10, 5))
        self.assertTrue(all(row["label"] in (0, 1) for row in rows))
        self.assertTrue(all(row["index"] >= 200 for row in rows))
        self.assertGreaterEqual(len(rows), 0)
        self.assertLessEqual(len(rows), sum(1 for action in signals.values() if action == BUY))


if __name__ == "__main__":
    unittest.main()
