import tempfile
import unittest
from pathlib import Path
from time import time

from paper_live import PaperLive, prices_from_quotes, quote_of


def quotes(rows):
    return [{"venue": venue, "symbol": symbol, "bid": price * 0.999,
             "ask": price * 1.001, "ts": time()}
            for venue, symbol, price in rows]


class QuoteParsingTest(unittest.TestCase):
    def test_mid_price_needs_two_valid_sides(self):
        prices = prices_from_quotes([
            {"venue": "Kraken", "symbol": "BTC", "bid": 100.0, "ask": 102.0},
            {"venue": "Kraken", "symbol": "ETH", "bid": 0, "ask": 5},
            {"venue": "Kraken", "symbol": "SOL", "bid": 3, "ask": 2},
            "kaputt",
        ])
        self.assertEqual(prices, {"Kraken:BTC": 101.0})

    def test_bare_symbols_are_eur_and_suffixes_win(self):
        self.assertEqual(quote_of("BTC"), "EUR")
        self.assertEqual(quote_of("BTCUSDT"), "USDT")
        self.assertEqual(quote_of("EUR"), "EUR")
        self.assertIsNone(quote_of(None))


class PaperLiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.live = PaperLive(Path(self.tmp.name), budget_eur=100, max_positions=10, max_share=0.1)

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def test_tick_opens_tickets_and_keeps_a_reserve(self):
        report = self.live.tick(quotes([(venue, symbol, 100.0) for venue, symbol in
                                        [("Kraken", "BTC"), ("Kraken", "ETH"), ("Bitstamp", "SOL"),
                                         ("Bitstamp", "ADA"), ("Coinbase", "XRP")]]))
        self.assertEqual(len(report["opened"]), 5)
        self.assertEqual(report["positions"], 5)
        self.assertGreater(report["cash_by_quote"]["EUR"], 0)
        self.assertLess(report["equity_eur"], 100)
        self.assertTrue(report["paper_only"])
        self.assertFalse(report["order_permission"])

    def test_exposure_cap_leaves_cash_for_later_ticks(self):
        many = [(f"V{index % 3}", f"C{index}", 10.0 + index) for index in range(20)]
        report = self.live.tick(quotes(many))
        self.assertLessEqual(len(report["opened"]), 8)

    def test_snapshot_reports_balances_and_tickets_without_a_price(self):
        self.live.tick(quotes([("Kraken", "BTC", 100.0)]))
        snap = self.live.snapshot()
        self.assertFalse(snap["running"])
        self.assertEqual(snap["position_count"], 1)
        self.assertEqual(snap["cash_by_quote"]["USDT"], 0)
        self.assertEqual(snap["tickets"][0]["side"], "BUY")
        self.assertAlmostEqual(snap["tickets"][0]["price_quote"], 100.1)
        self.assertAlmostEqual(snap["positions"][0]["price_quote"], 99.9)
        self.assertIn("equity_eur", snap)

    def test_unpriced_tick_changes_nothing(self):
        self.assertEqual(self.live.tick({}),
                         self.live.tick({"kaputt": 0}))

    def test_close_cash_like_sells_only_stablecoins_at_a_fresh_bid(self):
        self.live.account.deposit("EUR", 100)
        self.live.account.buy("Kraken:USDT", "EUR", "USDT", 10.0, 1.0)
        self.live.account.buy("Kraken:BTC", "EUR", "BTC", 10.0, 100.0)
        self.live._quotes = lambda: quotes([("Kraken", "USDT", 1.0),
                                            ("Kraken", "BTC", 100.0)])
        before = self.live.snapshot()
        self.assertEqual(before["cash_like_count"], 1)
        result = self.live.close_cash_like()
        self.assertEqual([row["market"] for row in result["closed"]], ["Kraken:USDT"])
        after = result["snapshot"]
        self.assertEqual(after["cash_like_count"], 0)
        self.assertEqual(after["position_count"], 1)
        self.assertTrue(any(row["reason"] == "cash_like_cleanup"
                            for row in after["tickets"]))

    def test_stablecoin_without_a_fresh_quote_is_skipped(self):
        self.live.account.deposit("EUR", 100)
        self.live.account.buy("Kraken:USDT", "EUR", "USDT", 10.0, 1.0)
        self.live._quotes = lambda: []
        result = self.live.close_cash_like()
        self.assertEqual(result["closed"], [])
        self.assertEqual(result["skipped"], ["Kraken:USDT"])
        self.assertEqual(result["snapshot"]["cash_like_count"], 1)

    def test_drawdown_guard_stops_new_entries(self):
        self.assertFalse(self.live._guard(110) >= 0.15)
        self.assertFalse(self.live.halted)
        self.live._guard(93.5)
        self.assertTrue(self.live.halted)
        self.assertEqual(self.live.engine.max_exposure_eur, 0.0)
        self.assertIn("Drawdown", self.live.halt_reason)
        self.assertTrue(self.live.snapshot()["halted"])


if __name__ == "__main__":
    unittest.main()
