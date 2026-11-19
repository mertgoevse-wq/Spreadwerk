import tempfile
import unittest
from pathlib import Path

from multi_quote_paper import MultiQuotePaper, split_budget


class MultiQuotePaperTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.book = MultiQuotePaper(Path(self.tmp.name) / "paper.db",
                                    fee_bps=0, fx={"USDT": 0.9, "USDC": 0.95})

    def tearDown(self):
        self.tmp.cleanup()

    def test_fx_and_separate_quote_inventory(self):
        self.book.deposit("EUR", 900)
        self.book.deposit("USDT", 100)
        self.book.buy("BTCUSDT", "USDT", "BTC", 90, 50_000)
        snapshot = self.book.snapshot({"BTCUSDT": 50_000})
        self.assertAlmostEqual(snapshot["cash_by_quote"]["USDT"], 0)
        self.assertAlmostEqual(snapshot["positions"][0]["quantity"], 0.002)
        self.assertAlmostEqual(snapshot["equity_eur"], 900 + 90)
        with self.assertRaises(ValueError):
            self.book.buy("ETHUSDT", "USDT", "ETH", 10, 2_000)

    def test_sell_returns_quote_cash_and_conversion(self):
        self.book.deposit("USDT", 100)
        self.book.buy("BTCUSDT", "USDT", "BTC", 90, 50_000)
        self.book.sell("BTCUSDT", 55_000)
        self.assertAlmostEqual(self.book.balances()["USDT"], 110)
        converted = self.book.convert("USDT", "EUR", 105)
        self.assertAlmostEqual(converted["received"], 94.5)
        self.assertAlmostEqual(self.book.balances()["EUR"], 94.5)

    def test_many_small_positions_respect_cap(self):
        markets = [{"pair": f"C{i}USDT", "symbol": f"C{i}", "quote": "USDT", "score": 100}
                   for i in range(40)]
        plan = split_budget(1000, markets, max_positions=20, max_share=0.05)
        self.assertEqual(len(plan["allocations"]), 20)
        self.assertTrue(all(row["amount_eur"] <= 50 for row in plan["allocations"]))
        self.assertLessEqual(plan["deployed_eur"], 1000)
        self.book.deposit("USDT", 1000 / 0.9)
        for row in plan["allocations"]:
            self.book.buy(row["market"], "USDT", row["symbol"], row["amount_eur"], 10)
        self.assertEqual(len(self.book.snapshot({row["market"]: 10 for row in plan["allocations"]})["positions"]), 20)

    def test_rejects_unknown_quote_and_invalid_amounts(self):
        with self.assertRaises(ValueError):
            self.book.buy("XBT", "GBP", "BTC", 10, 100)
        with self.assertRaises(ValueError):
            self.book.deposit("USDT", -1)
        with self.assertRaises(ValueError):
            split_budget(0, [])


if __name__ == "__main__":
    unittest.main()
