from dataclasses import replace
from unittest import TestCase

from model_features import BUY, HOLD, SELL, Bar
from strategies import SPECS, compare, momentum_signals, pair_signals, registry


def make_bars(size=260):
    bars = []
    price = 100.0
    for index in range(size):
        wave = 3.0 if (index // 12) % 2 else -2.0
        price = max(20.0, price + wave + (0.05 if index % 7 == 0 else 0.0))
        bars.append(Bar(index * 86_400, (index + 1) * 86_400, price, price + 1.5,
                        price - 1.5, price, 10.0, 8.0 + (index % 5), 0.3 if index % 3 else -0.3))
    return bars


class StrategyTests(TestCase):
    def setUp(self):
        self.bars = make_bars()
        self.rules = {"step": 0.00001, "min_base": 0.00001, "min_quote": 5.0}

    def test_registry_marks_unavailable_families_honestly(self):
        keys = {item["key"] for item in registry()}
        self.assertIn("momentum", keys)
        self.assertTrue({"rsi_reversion", "bollinger", "macd"} <= keys)
        self.assertFalse(SPECS["triangular"].available)
        self.assertIn("nicht enthalten", SPECS["triangular"].reason)

    def test_signals_are_causal_and_execute_on_the_next_bar(self):
        full = momentum_signals(self.bars)
        cutoff = 150
        prefix = momentum_signals(self.bars[:cutoff + 1])
        for index, action in prefix.items():
            self.assertLessEqual(index, cutoff)
            self.assertEqual(action, full[index])
        self.assertTrue(all(index >= 51 for index in full))

    def test_comparison_applies_costs_and_never_promotes_negative(self):
        result = compare(self.bars, self.rules)
        self.assertEqual(result["initial_eur"], 25)
        self.assertTrue(result["buy_hold"]["ending_eur"] > 0)
        tested = [item for item in result["results"] if item["available"]]
        self.assertGreaterEqual(len(tested), 4)
        for item in tested:
            self.assertIn(item["status"], {"REJECTED_NEGATIVE", "NO_TRADES",
                                           "NOT_QUALIFIED", "PAPER_CANDIDATE"})
            if item["ending_eur"] < 25:
                self.assertEqual(item["status"], "REJECTED_NEGATIVE")

    def test_pair_signals_require_aligned_series(self):
        with self.assertRaises(ValueError):
            pair_signals(self.bars, self.bars[:-1])
        second = [replace(bar, close=bar.close * 1.01, open=bar.open * 1.01,
                          high=bar.high * 1.01, low=bar.low * 1.01) for bar in self.bars]
        signals = pair_signals(self.bars, second)
        self.assertTrue(all(action in (BUY, HOLD, SELL) for action in signals.values()))
