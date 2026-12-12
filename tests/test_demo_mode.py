"""The demo feed is synthetic, two-sided and never touches a socket."""
from __future__ import annotations

import unittest

from demo_mode import DEMO_MARKETS, DemoFeed, demo_quotes


class DemoFeedTest(unittest.TestCase):
    def test_quotes_are_two_sided_and_labelled(self):
        quotes = demo_quotes(now=1_800_000_000.0)
        self.assertEqual(len(quotes), len(DEMO_MARKETS))
        for quote in quotes:
            self.assertLess(quote["bid"], quote["ask"])
            self.assertGreater(quote["bid"], 0)
            self.assertEqual(quote["ts"], 1_800_000_000.0)
            self.assertEqual(quote["source_ts"], 1_800_000_000.0)

    def test_snapshot_is_empty_before_start_and_demo_after(self):
        feed = DemoFeed()
        self.assertEqual(feed.snapshot()["quotes"], [])
        feed.start()
        frame = feed.snapshot()
        self.assertTrue(frame["demo"])
        self.assertEqual(frame["source"], "demo")
        self.assertTrue(frame["quotes"])
        self.assertEqual(set(frame["venues"].values()), {"Demo"})
        feed.stop()
        self.assertEqual(feed.snapshot()["quotes"], [])

    def test_prices_move_slowly_between_ticks(self):
        first = {row["symbol"]: row["bid"] for row in demo_quotes(now=1_000.0)}
        second = {row["symbol"]: row["bid"] for row in demo_quotes(now=1_060.0)}
        for symbol, price in first.items():
            change = abs(second[symbol] / price - 1)
            self.assertLess(change, 0.02, symbol)


if __name__ == "__main__":
    unittest.main()
