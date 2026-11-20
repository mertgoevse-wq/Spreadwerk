import tempfile
import unittest
from pathlib import Path

from multi_quote_live import LiveMultiQuote, is_cash_like
from multi_quote_paper import MultiQuotePaper


class LiveMultiQuoteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.account = MultiQuotePaper(Path(self.tmp.name) / "paper.db", fee_bps=10)
        self.live = LiveMultiQuote(self.account, budget_eur=100, max_positions=5,
                                   max_share=0.4, min_ticket=1.0,
                                   take_profit_bps=200, stop_bps=100, cooldown_seconds=0,
                                   convert_min_eur=1.0)

    def tearDown(self):
        self.tmp.cleanup()

    def test_funding_converts_and_never_double_deposits(self):
        first = self.live.fund(100)
        self.assertTrue(first["funded"])
        self.assertEqual(self.account.balances()["EUR"], 100)
        self.assertFalse(self.live.fund(100)["funded"])
        self.assertEqual(self.account.balances()["EUR"], 100)

    def test_tick_opens_split_quote_positions(self):
        self.live.fund(100)
        self.live.watch_market("BTC/USDT", "USDT", "BTC", 50_000)
        self.live.watch_market("ETH/USDC", "USDC", "ETH", 2_000)
        report = self.live.tick({"BTC/USDT": 50_000, "ETH/USDC": 2_000}, now=1000)
        self.assertEqual(len(report["opened"]), 2)
        self.assertEqual(report["positions"], 2)
        self.assertTrue(report["paper_only"])
        self.assertFalse(report["order_permission"])
        balances = self.account.balances()
        self.assertGreater(balances["USDT"], 0)
        self.assertGreater(balances["USDC"], 0)

    def test_take_profit_closes_a_position(self):
        self.live.fund(100)
        self.live.watch_market("BTC/USDT", "USDT", "BTC", 50_000)
        self.live.tick({"BTC/USDT": 50_000}, now=1000)
        report = self.live.tick({"BTC/USDT": 52_000}, now=2000)
        self.assertEqual(len(report["closed"]), 1)
        self.assertEqual(report["closed"][0]["reason"], "take_profit")
        self.assertEqual(report["positions"], 0)

    def test_stablecoin_is_not_opened_but_still_closed(self):
        self.live.fund(100)
        self.live.watch_market("Kraken:USDT", "EUR", "USDT", 0.86)
        self.live.watch_market("Kraken:DAI", "EUR", "DAI", 0.86)
        self.live.watch_market("Kraken:BTC", "EUR", "BTC", 50_000)
        report = self.live.tick({"Kraken:USDT": 0.86, "Kraken:DAI": 0.86, "Kraken:BTC": 50_000}, now=1000)
        self.assertEqual([ticket["market"] for ticket in report["opened"]], ["Kraken:BTC"])
        self.assertTrue(is_cash_like("USDT"))
        self.assertFalse(is_cash_like("BTCUSDT"))
        self.assertTrue(is_cash_like("EURCV"))
        self.assertFalse(is_cash_like("BTC"))

    def test_unpriced_market_is_not_bought(self):
        self.live.fund(100)
        self.live.watch_market("BTC/USDT", "USDT", "BTC", 50_000)
        report = self.live.tick({}, now=1000)
        self.assertEqual(report["opened"], [])
        self.assertEqual(report["positions"], 0)


if __name__ == "__main__":
    unittest.main()
