import unittest
from io import StringIO

from orderbook_lab import contiguous_bars, minute_bars
from research import SECOND, _quote_events


class OrderBookLabTests(unittest.TestCase):
    def test_receiver_minutes_and_native_quote_features_without_carry(self):
        rows = StringIO(
            "exchange,symbol,timestamp,local_timestamp,ask_amount,ask_price,bid_price,bid_amount\n"
            "binance,BTCEUR,300000001,60000001,1,101,99,3\n"
            "binance,BTCEUR,300000001,119999999,3,104,102,1\n"
            "binance,BTCEUR,300000001,120000000,0,110,109,1\n"
            "binance,BTCEUR,300000001,180000000,2,99,97,2\n"
            "binance,BTCEUR,300000001,240000000,2,100,98,2\n"
        )
        counts = {"updates": 0, "invalid_books": 0}
        events = _quote_events(rows, "binance", "BTC", 0, 300 * SECOND, counts, None)
        bars = list(minute_bars(events))

        self.assertEqual(counts, {"updates": 5, "invalid_books": 1})
        self.assertEqual([(bar.start, bar.end) for bar in bars], [(60, 120), (180, 240), (240, 300)])
        first = bars[0]
        self.assertEqual((first.open, first.high, first.low, first.close), (100, 103, 100, 103))
        self.assertEqual(first.volume, 2)
        self.assertAlmostEqual(first.spread_bps, (2 / 100 + 2 / 103) * 5000)
        self.assertEqual(first.imbalance, 0)
        self.assertEqual(contiguous_bars(bars), bars[1:])

    def test_equal_windows_select_earliest_instead_of_looking_at_returns(self):
        quotes = [(60 * SECOND, (101, 100, 1, 1)), (180 * SECOND, (200, 100, 1, 1))]
        bars = list(minute_bars(quotes))
        self.assertEqual(contiguous_bars(bars), bars[:1])
        self.assertEqual(contiguous_bars([]), [])
