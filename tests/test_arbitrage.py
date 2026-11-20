import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from arbitrage import PaperArbitrage


def frame(ts, kraken=100, coinbase=100):
    return [
        dict(venue=venue, symbol="BTC", bid=price - 0.01, ask=price,
             bid_size=1, ask_size=1, ts=ts, min_base=0.001,
             min_quote=1, step=0.0001)
        for venue, price in [("Kraken", kraken), ("Coinbase", coinbase)]
    ]


class ArbitrageTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "paper.db"
        self.bot = PaperArbitrage(self.path, {"Kraken": 80, "Coinbase": 60})

    def test_new_ledger_uses_the_configured_capital_once(self):
        fresh = TemporaryDirectory()
        self.addCleanup(fresh.cleanup)
        path = Path(fresh.name) / "fresh.db"
        account = PaperArbitrage(path, {"Kraken": 80, "Coinbase": 60}, capital_eur=250)
        snapshot = account.snapshot()
        self.assertEqual(snapshot["initial_eur"], 250)
        self.assertAlmostEqual(snapshot["cash_eur"], 250)
        self.assertEqual(len(snapshot["funding"]), 1)
        self.assertAlmostEqual(snapshot["funding"][0]["amount_eur"], 225.0)

    def test_existing_ledger_is_never_topped_up(self):
        self.bot.update(frame(100), 100, running=True)
        before = self.bot.snapshot()
        for target in (250, 250, 25):
            reopened = PaperArbitrage(self.path, {"Kraken": 80, "Coinbase": 60}, capital_eur=target)
            reopened.update(frame(101), 101, running=True)
            after = reopened.snapshot()
            # The account keeps its actual 25 EUR start; the target is only shown.
            self.assertEqual(after["initial_eur"], 25)
            self.assertEqual(after["configured_capital_eur"], float(target))
            self.assertEqual(after["capital_mismatch_eur"], float(target - 25))
            self.assertAlmostEqual(after["cash_eur"], before["cash_eur"])
            self.assertEqual(after["funding"], before["funding"])
            self.assertAlmostEqual(after["pnl_eur"], before["pnl_eur"])
            self.assertEqual(after["trade_count"], before["trade_count"])

    def test_inventory_then_later_quote_confirmation(self):
        self.bot.update(frame(100), 100, running=True)
        self.bot.update(frame(101, coinbase=103), 101, running=True)
        self.assertEqual(self.bot.snapshot()["trades"], [])
        self.bot.update(frame(102, coinbase=103), 102, running=True)
        snapshot = self.bot.snapshot()
        self.assertEqual(len(snapshot["trades"]), 1)
        self.assertEqual(snapshot["initial_eur"], 25)
        self.assertGreater(snapshot["trades"][0]["net_eur"], 0)
        self.assertTrue(all(row["cash_eur"] >= 0 for row in snapshot["balances"]))
        self.assertEqual(PaperArbitrage(self.path, {"Kraken": 80, "Coinbase": 60})
                         .snapshot()["trades"], snapshot["trades"])

    def test_identical_cached_quotes_do_not_confirm(self):
        self.bot.update(frame(100), 100, running=True)
        for now in (101, 102, 103, 106):
            self.bot.update(frame(101, coinbase=103), now, running=True)
        self.assertEqual(self.bot.snapshot()["trades"], [])

    def test_profit_must_survive_costs_and_minimums(self):
        self.bot.update(frame(100), 100, running=True)
        for ts in (101, 102):
            self.bot.update(frame(ts, coinbase=101), ts, running=True)
        self.assertFalse(any(item["eligible"] for item in self.bot.opportunities))
        for ts in (103, 104):
            quotes = frame(ts, coinbase=103)
            quotes[1]["min_quote"] = 20
            self.bot.update(quotes, ts, running=True)
        self.assertEqual(self.bot.snapshot()["trades"], [])

    def test_pause_cancels_pending_order(self):
        self.bot.update(frame(100), 100, running=True)
        self.bot.update(frame(101, coinbase=103), 101, running=True)
        self.bot.update(frame(102, coinbase=103), 102, running=False)
        self.bot.update(frame(103, coinbase=103), 103, running=True)
        self.assertEqual(self.bot.snapshot()["trades"], [])

    def test_missing_inventory_quote_leaves_equity_unknown(self):
        self.bot.update(frame(100), 100, running=True)
        self.bot.update(frame(100), 110, running=False)
        self.assertIsNone(self.bot.snapshot()["equity_eur"])

    def test_live_calibration_learns_adverse_movement_only_from_new_frames(self):
        for ts in range(100, 128):
            quotes = frame(ts, kraken=100 if ts % 2 else 101)
            self.bot.update(quotes, ts, running=False)
            self.bot.update(quotes, ts + 0.1, running=False)
        result = self.bot.calibration_snapshot()
        self.assertEqual(result["samples"], 54)
        self.assertGreater(result["max_extra_bps"], 50)

    def test_historical_buffer_can_only_raise_the_profit_floor(self):
        self.bot.update(frame(100), 100, running=True)
        self.bot.load_historical_buffers({
            "evidence": "quote_replay", "results": {
                "BTC-EUR": {"kraken_to_coinbase": {"calibrated_buffer_bps": 200,
                                                  "holdout": {"paired_delay_rows": 30}}},
            },
        })
        self.bot.update(frame(101, coinbase=103), 101, running=True)
        self.assertFalse(any(row["eligible"] for row in self.bot.opportunities))

    def test_a_market_without_a_balance_is_observation_only(self):
        self.bot.update(frame(100), 100, running=True)
        for ts in (101, 102):
            quotes = frame(ts)
            quotes.append(dict(quotes[1], venue="Bitstamp", bid=130, ask=131))
            self.bot.update(quotes, ts, running=True)
        self.assertTrue(any(row["sell"] == "Bitstamp" for row in self.bot.observations))
        self.assertFalse(any(row["sell"] == "Bitstamp" for row in self.bot.opportunities))
        self.assertEqual(self.bot.snapshot()["trades"], [])

    def test_snapshot_reports_blocked_by_cost_count_and_drawdown(self):
        import sqlite3
        from contextlib import closing

        self.assertEqual(self.bot.snapshot()["max_drawdown_pct"], 0.0)
        self.assertEqual(self.bot.snapshot()["max_drawdown_eur"], 0.0)
        self.assertEqual(self.bot.snapshot()["blocked_by_cost_count"], 0)

        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany(
                "INSERT INTO paper_equity (ts, equity_eur) VALUES (?, ?)",
                [(90, 25.0), (95, 30.0), (98, 25.0)],
            )
        dd_snap = self.bot.snapshot()
        self.assertEqual(dd_snap["max_drawdown_eur"], 5.0)
        self.assertAlmostEqual(dd_snap["max_drawdown_pct"], round((5.0 / 30.0) * 100.0, 6))

        self.bot.update(frame(100), 100, running=True)
        # 1% spread (< ~1.6% hurdle from 80+60+10+10 bps) is blocked by Gebühren und Puffer
        self.bot.update(frame(101, kraken=100, coinbase=101), 101, running=True)
        blocked_snap = self.bot.snapshot()
        self.assertGreaterEqual(blocked_snap["blocked_by_cost_count"], 1)

        # Price drop on seeded inventory increases drawdown and handles missing quotes safely
        self.bot.update(frame(102, kraken=80, coinbase=80), 102, running=True)
        dropped_snap = self.bot.snapshot()
        self.assertGreater(dropped_snap["max_drawdown_pct"], 0.0)
        self.assertGreater(dropped_snap["max_drawdown_eur"], 0.0)
