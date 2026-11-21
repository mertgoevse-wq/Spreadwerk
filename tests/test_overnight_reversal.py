from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from model_features import Bar
from overnight_reversal import review, symbol_rows

START = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp())


def make_bars(signal_at=25, signal=0.0, next_gap=0.0, count=32):
    bars, price = [], 100.0
    for index in range(count):
        opening = price
        intraday = signal if index == signal_at else (0.006 if index % 2 else -0.006)
        close = opening * (1 + intraday)
        if index == signal_at + 2:
            opening = close * (1 + next_gap)
            close = opening
        bars.append(Bar(START + index * 86_400, START + (index + 1) * 86_400,
                        opening, max(opening, close) * 1.001,
                        min(opening, close) * 0.999, close, 1_000))
        price = close
    return bars


def day(index):
    return datetime.fromtimestamp(START + index * 86_400, UTC).date().isoformat()


class OvernightTests(unittest.TestCase):
    def test_signal_is_known_before_entry_and_exit_is_next_open(self):
        bars = make_bars(signal=-0.04, next_gap=0.02)
        rows = symbol_rows("TEST", bars, entry_z=2.0, costs_bps=0)
        chosen = [row for row in rows if row["signal_day"] == day(25)]
        self.assertEqual(len(chosen), 1)
        row = chosen[0]
        self.assertEqual(row["entry"], day(26))
        self.assertEqual(row["exit"], day(27))
        self.assertEqual(row["direction"], 1)
        self.assertGreater(row["gross_pct"], 0)
        self.assertEqual(row["proxy"], True)
        self.assertEqual(row["entry_index"], 26)
        self.assertLessEqual(row["entry_index"], row["exit_index"])

    def test_short_leg_pays_borrow_and_costs(self):
        bars = make_bars(signal=0.04, next_gap=-0.02)
        free = [row for row in symbol_rows("TEST", bars, entry_z=2.0,
                                           costs_bps=0, borrow_bps=0)
                if row["signal_day"] == day(25)][0]
        charged = [row for row in symbol_rows("TEST", bars, entry_z=2.0,
                                              costs_bps=10, borrow_bps=500)
                   if row["signal_day"] == day(25)][0]
        self.assertEqual(free["direction"], -1)
        self.assertEqual(free["gross_pct"], charged["gross_pct"])
        self.assertGreater(charged["borrow_pct"], 0)
        self.assertLess(charged["net_pct"], free["net_pct"])

    def test_missing_auction_data_stays_proxy_and_cannot_pass(self):
        data = {"TEST": (make_bars(signal=-0.04, count=100), {})}
        with tempfile.TemporaryDirectory() as folder:
            result = review(data, folder, entry_z=0.5)
        self.assertIn(result["status"], {"proxy_only", "insufficient_data"})
        self.assertEqual(result["auction_fills"], 0)
        self.assertFalse(result["verdict"]["passes"])
        self.assertFalse(result["promotion_allowed"])

    def test_auction_prints_are_used_when_present(self):
        data = {"TEST": (make_bars(signal=-0.04, count=100), {})}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "global"
            path.mkdir()
            (path / "auctions.json").write_text(json.dumps({
                "source": "test auction feed",
                "auctions": {"TEST": {day(26): {"open": 100.0, "close": 101.0},
                                       day(27): {"open": 99.0, "close": 100.0}}},
            }), encoding="utf-8")
            result = review(data, folder, entry_z=0.5)
        self.assertTrue(result["auction_data_present"])
        row = next(row for row in result["rows"]
                   if row["signal_day"] == day(25))
        self.assertEqual(row["entry"], day(26))
        self.assertEqual(row["auction_fill"], True)
        self.assertFalse(row["proxy"])


if __name__ == "__main__":
    unittest.main()
