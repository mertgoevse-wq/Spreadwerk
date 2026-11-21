from __future__ import annotations

import math
import unittest

from model_features import Bar
from strategies import SIGNALS

START = 1_700_000_000
DAY = 86_400


def series(length=620):
    bars = []
    for index in range(length):
        trend = 100 + index * 0.08
        cycle = 6 * math.sin(index / 11) + 2 * math.cos(index / 5)
        close = trend + cycle
        bars.append(Bar(START + index * DAY, START + (index + 1) * DAY,
                        close - 0.4, close + 1.2, close - 1.3, close, 100_000 + index))
    return bars


class StrategyLookaheadTests(unittest.TestCase):
    def test_truncated_history_keeps_every_earlier_signal(self):
        bars = series()
        cut = 500
        for family, signal in SIGNALS.items():
            full = signal(bars)
            early = signal(bars[:cut])
            for index in range(cut - 1):
                self.assertEqual(full.get(index), early.get(index),
                                 f"{family} changed signal {index} after truncation")

    def test_corrupted_future_bars_do_not_rewrite_the_past(self):
        bars = series()
        cut = 480
        corrupted = bars[:cut] + [
            Bar(bar.start, bar.end, bar.close * 50, bar.close * 60,
                bar.close * 40, bar.close * 50, bar.volume * 1000)
            for bar in bars[cut:]
        ]
        for family, signal in SIGNALS.items():
            clean = signal(bars)
            dirty = signal(corrupted)
            for index in range(cut - 1):
                self.assertEqual(clean.get(index), dirty.get(index),
                                 f"{family} used future bars after index {index}")


if __name__ == "__main__":
    unittest.main()
