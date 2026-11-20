import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from multi_quote_live import LiveMultiQuote
from multi_quote_paper import MultiQuotePaper
from paper_live import PaperLive


def quotes(rows):
    return [{"venue": venue, "symbol": symbol, "bid": price * 0.999, "ask": price * 1.001}
            for venue, symbol, price in rows]


class PaperLiveBudgetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_new_ledger_funds_the_configured_start_exactly_once(self):
        live = PaperLive(self.dir, budget_eur=250, max_positions=5, max_share=0.02)
        live.tick(quotes([("Kraken", "BTC", 50_000.0)]))
        snap = live.snapshot()
        self.assertEqual(snap["configured_capital_eur"], 250.0)
        self.assertEqual(snap["start_capital_eur"], 250.0)
        self.assertEqual(snap["capital_mismatch_eur"], 0.0)
        self.assertAlmostEqual(snap["cash_eur"] + snap["positions_eur"], snap["equity_eur"], places=6)

        restarted = PaperLive(self.dir, budget_eur=250, max_positions=5, max_share=0.02)
        restarted.tick(quotes([("Kraken", "BTC", 50_000.0)]))
        self.assertEqual(restarted.snapshot()["start_capital_eur"], 250.0)
        self.assertEqual(restarted.snapshot()["funding"][0]["amount_eur"], 250.0)
        live.stop()
        restarted.stop()

    def test_legacy_ledger_keeps_its_real_start_capital(self):
        legacy = PaperLive(self.dir, budget_eur=100, max_positions=5, max_share=0.02)
        legacy.tick(quotes([("Kraken", "BTC", 50_000.0)]))
        legacy.stop()

        # A later configuration target must not top up the existing account.
        reopened = PaperLive(self.dir, budget_eur=250, max_positions=5, max_share=0.02)
        reopened.tick(quotes([("Kraken", "BTC", 50_000.0)]))
        snap = reopened.snapshot()
        self.assertEqual(snap["configured_capital_eur"], 250.0)
        self.assertEqual(snap["start_capital_eur"], 100.0)
        self.assertEqual(snap["capital_mismatch_eur"], 150.0)
        self.assertEqual(len(snap["funding"]), 1)
        reopened.stop()

    def test_wiped_ledger_is_not_refilled(self):
        account = MultiQuotePaper(self.dir / "wiped.db", fee_bps=10)
        live = LiveMultiQuote(account, budget_eur=100, max_positions=5, max_share=0.1)
        self.assertTrue(live.fund(100)["funded"])
        with closing(sqlite3.connect(account.path)) as db, db:
            db.execute("UPDATE balances SET cash=0")
        self.assertFalse(live.fund(100)["funded"])
        self.assertEqual(account.deposited_eur(), 100.0)
        self.assertEqual(account.balances()["EUR"], 0.0)

    def test_snapshot_separates_cash_and_unpriced_inventory(self):
        live = PaperLive(self.dir, budget_eur=100, max_positions=5, max_share=0.1)
        live.tick(quotes([("Kraken", "BTC", 50_000.0)]))
        snap = live.snapshot()
        self.assertTrue(snap["running"] is False)
        self.assertEqual(snap["position_count"], 1)
        self.assertEqual(snap["unpriced_count"], 1)
        self.assertFalse(snap["valuation_complete"])
        self.assertAlmostEqual(snap["cash_eur"], 90.0, places=6)
        # The remembered mark values the ticket, but it is flagged as stale.
        self.assertGreater(snap["positions_eur"], 0.0)
        self.assertAlmostEqual(snap["equity_eur"], 90.0 + snap["positions_eur"], places=6)
        self.assertIn("Kraken:BTC", snap["stale_marks"])
        self.assertEqual(snap["reserved_cash_eur"], 0.0)
        self.assertEqual(snap["start_capital_source"], "ledger")
        live.stop()

    def test_legacy_ledger_reconstructs_its_deposit_without_touching_balances(self):
        path = self.dir / "legacy.db"
        account = MultiQuotePaper(path, fee_bps=10)
        account.deposit("EUR", 100)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DELETE FROM funding")
        account.buy("Kraken:BTC", "EUR", "BTC", 10.0, 100.0)
        self.assertEqual(account.funding_source(), "none")

        reopened = MultiQuotePaper(path, fee_bps=10)
        result = reopened.reconstruct_funding()
        self.assertTrue(result["reconstructed"])
        self.assertEqual(reopened.funding_source(), "reconstructed")
        self.assertAlmostEqual(reopened.deposited_eur(), 100.0, places=6)
        self.assertAlmostEqual(reopened.balances()["EUR"], 90.0)
        self.assertEqual(reopened.position_count(), 1)
        # Running it again must not add a second audit row.
        self.assertFalse(reopened.reconstruct_funding()["reconstructed"])
        self.assertAlmostEqual(reopened.deposited_eur(), 100.0, places=6)


if __name__ == "__main__":
    unittest.main()
