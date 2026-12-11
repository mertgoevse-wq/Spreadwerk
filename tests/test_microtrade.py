import json
import tempfile
import unittest
from pathlib import Path

from microtrade import CONFIRM_RESET, MicroConfig, MicroTrader
from multi_quote_paper import MultiQuotePaper

SYMBOLS = ("BTC", "ETH", "SOL", "XRP", "ADA")


def micro_config(**overrides):
    base = dict(window=12, min_samples=10, entry_z=1.5, exit_z=0.25,
                max_positions=10, min_seconds_between_entries=0.0,
                cooldown_after_stop_seconds=0.0, max_entries_per_hour=60,
                max_spread_bps=40.0, take_profit_bps=120.0, stop_bps=90.0,
                max_hold_seconds=900.0, ticket_share=0.02, max_ticket_eur=25.0,
                daily_loss_limit_pct=3.0, kill_drawdown_pct=10.0)
    base.update(overrides)
    return MicroConfig(**base)


class MicroTraderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.account = MultiQuotePaper(self.dir / "paper.db", fee_bps=10)
        self.account.deposit("EUR", 100.0)

    def tearDown(self):
        self.tmp.cleanup()

    def trader(self, *, state="state.json", **overrides):
        trader = MicroTrader(self.account, config=micro_config(**overrides),
                             state_path=self.dir / state)
        trader.start(now=900.0)
        return trader

    def fresh_account(self, name):
        account = MultiQuotePaper(self.dir / name, fee_bps=10)
        account.deposit("EUR", 100.0)
        return account

    @staticmethod
    def quote(market, price, spread_bps=2.0):
        half = price * spread_bps / 20_000
        return {market: (price - half, price + half)}

    def dip(self, trader, market="Kraken:BTC", *, start=1_000.0, ticks=12,
            step=1.0, spread_bps=2.0):
        """A steady fall creates a negative z-score; collect what it opened."""
        opened, closed = [], []
        for index in range(ticks):
            report = trader.step(self.quote(market, start - index * step, spread_bps),
                                 now=1_000.0 + index * 20.0)
            opened.extend(report["opened"])
            closed.extend(report["closed"])
        return {"opened": opened, "closed": closed}

    # ---------------------------------------------------------------- entries
    def test_entries_need_a_two_sided_recent_quote(self):
        trader = self.trader()
        self.assertEqual(trader.step({}, now=1_000.0)["opened"], [])
        self.assertEqual(trader.open, {})
        self.assertEqual(trader.step({"Kraken:BTC": (0.0, 100.0)}, now=1_020.0)["opened"], [])
        self.assertEqual(trader.open, {})

    def test_micro_ticket_is_a_small_share_of_equity(self):
        trader = self.trader()
        report = self.dip(trader)
        self.assertEqual(len(report["opened"]), 1)
        ticket = report["opened"][0]
        self.assertEqual(ticket["amount_eur"], 2.0)
        self.assertEqual(ticket["reason"], "micro_dip")
        self.assertEqual(trader.open["Kraken:BTC"]["adopted"], False)

    def test_entry_respects_the_ticket_ceiling(self):
        trader = self.trader(ticket_share=0.20, max_ticket_eur=7.5)
        report = self.dip(trader)
        self.assertAlmostEqual(report["opened"][0]["amount_eur"], 7.5, places=2)

    def test_a_wide_spread_is_skipped(self):
        trader = self.trader()
        report = self.dip(trader, spread_bps=200.0)
        self.assertEqual(report["opened"], [])

    def test_one_ticket_per_symbol_across_venues(self):
        trader = self.trader()
        opened = []
        for index in range(12):
            price = 1_000.0 - index
            report = trader.step({"Kraken:BTC": (price - 0.1, price + 0.1),
                                  "Bitstamp:BTC": (price - 0.2, price + 0.2)},
                                 now=1_000.0 + index * 20.0)
            opened.extend(report["opened"])
        self.assertEqual(len(opened), 1)
        self.assertEqual(len(trader.open), 1)

    def test_max_positions_caps_the_book(self):
        trader = self.trader(max_positions=2)
        opened = []
        for index in range(12):
            price = 1_000.0 - index
            report = trader.step({f"Kraken:{symbol}": (price - 0.1, price + 0.1)
                                  for symbol in SYMBOLS}, now=1_000.0 + index * 20.0)
            opened.extend(report["opened"])
        self.assertEqual(len(opened), 2)
        self.assertEqual(len(trader.open), 2)

    def test_hourly_entry_cap_is_hard(self):
        trader = self.trader(max_entries_per_hour=2)
        opened = 0
        for index in range(12):
            price = 1_000.0 - index
            report = trader.step({f"Kraken:{symbol}": (price - 0.1, price + 0.1)
                                  for symbol in SYMBOLS}, now=1_000.0 + index * 20.0)
            opened += len(report["opened"])
        self.assertEqual(opened, 2)
        self.assertIn("Stundengrenze", trader.entries_blocked or "")

    # ----------------------------------------------------------------- exits
    def test_take_profit_books_a_win_after_costs(self):
        trader = self.trader()
        self.dip(trader)
        entry = trader.open["Kraken:BTC"]["entry_price"]
        report = trader.step(self.quote("Kraken:BTC", entry * 1.02), now=1_300.0)
        self.assertEqual(len(report["closed"]), 1)
        self.assertEqual(report["closed"][0]["reason"], "take_profit")
        self.assertGreater(report["closed"][0]["pnl_eur"], 0)
        stats = trader.stats()
        self.assertEqual((stats["trades"], stats["wins"], stats["win_rate"]), (1, 1, 1.0))
        self.assertLess(stats["expectancy_bps"], stats["avg_gross_bps"])

    def test_stop_books_a_loss_and_sets_a_cooldown(self):
        trader = self.trader(cooldown_after_stop_seconds=120)
        self.dip(trader)
        entry = trader.open["Kraken:BTC"]["entry_price"]
        report = trader.step(self.quote("Kraken:BTC", entry * 0.98), now=1_300.0)
        self.assertEqual(report["closed"][0]["reason"], "stop")
        self.assertLess(report["closed"][0]["pnl_eur"], 0)
        self.assertGreater(trader.cooldown_until, 1_300.0)
        self.assertEqual(trader.stats()["losses"], 1)

    def test_time_stop_closes_a_flat_position(self):
        trader = self.trader(max_hold_seconds=30.0, exit_z=5.0,
                            take_profit_bps=5_000.0, stop_bps=2_000.0)
        self.dip(trader)
        entry = trader.open["Kraken:BTC"]["entry_price"]
        quote = self.quote("Kraken:BTC", entry)
        self.assertEqual(trader.step(quote, now=1_239.0)["closed"], [])
        report = trader.step(quote, now=1_260.0)
        self.assertEqual(report["closed"][0]["reason"], "time_stop")

    def test_mean_reversion_closes_when_the_dip_is_gone(self):
        trader = self.trader(take_profit_bps=5_000.0, stop_bps=2_000.0,
                            max_hold_seconds=86_400.0)
        self.dip(trader)
        entry = trader.open["Kraken:BTC"]["entry_price"]
        report = trader.step(self.quote("Kraken:BTC", entry * 1.005), now=1_260.0)
        self.assertEqual(report["closed"][0]["reason"], "mean_reverted")

    def test_a_missing_quote_keeps_the_book_and_the_valuation(self):
        trader = self.trader()
        self.dip(trader)
        report = trader.step({"Kraken:ETH": (2_000.0, 2_000.1)}, now=1_300.0)
        self.assertIn("Kraken:BTC", trader.open)
        self.assertIsNone(report["entries_blocked"])
        self.assertGreater(report["equity_eur"], 99.0)
        snapshot = trader.snapshot({})
        self.assertGreater(snapshot["equity_eur"], 99.0)
        self.assertGreater(snapshot["positions"][0]["price_quote"], 0.0)

    def test_a_restart_without_marks_values_positions_at_cost(self):
        trader = self.trader()
        self.dip(trader)
        restored = MicroTrader(self.account, config=trader.config,
                              state_path=self.dir / "state.json")
        self.assertIn("Kraken:BTC", restored.open)
        snapshot = restored.snapshot({})
        self.assertGreater(snapshot["equity_eur"], 99.5)
        self.assertGreater(snapshot["day"]["pnl_pct"], -3.0)
        self.assertIsNone(snapshot["entries_blocked"])

    # ------------------------------------------------------------------ risk
    def test_daily_loss_limit_blocks_entries_but_not_exits(self):
        trader = self.trader(ticket_share=0.20, max_ticket_eur=50.0,
                            stop_bps=2_000.0, kill_drawdown_pct=50.0,
                            max_hold_seconds=30.0, exit_z=5.0)
        self.dip(trader)
        entry = trader.open["Kraken:BTC"]["entry_price"]
        report = trader.step(self.quote("Kraken:BTC", entry * 0.6), now=1_260.0)
        self.assertIn("Tagesverlust", report["entries_blocked"])
        self.assertEqual(trader.open, {})  # the time stop still closed the position

    def test_kill_drawdown_halts_and_flattens(self):
        trader = self.trader(ticket_share=0.20, max_ticket_eur=50.0,
                            stop_bps=2_000.0, kill_drawdown_pct=5.0)
        self.dip(trader)
        entry = trader.open["Kraken:BTC"]["entry_price"]
        report = trader.step(self.quote("Kraken:BTC", entry * 0.5), now=1_300.0)
        self.assertTrue(report["halted"])
        self.assertEqual(report["closed"][0]["reason"], "kill_flatten")
        self.assertEqual(trader.open, {})
        later = self.dip(trader, market="Kraken:ETH", start=2_000.0)
        self.assertEqual(later["opened"], [])

    def test_kill_flattens_open_positions_after_a_restart(self):
        trader = self.trader()
        self.dip(trader)
        trader.kill("Notaus-Test")
        restored = MicroTrader(self.account, config=trader.config,
                              state_path=self.dir / "state.json")
        restored.start(now=1_300.0)
        entry = restored.open["Kraken:BTC"]["entry_price"]
        report = restored.step(self.quote("Kraken:BTC", entry), now=1_300.0)
        self.assertEqual(report["closed"][0]["reason"], "kill_flatten")
        self.assertEqual(restored.open, {})
        self.assertTrue(restored.snapshot({})["halted"])

    def test_realized_pnl_counts_both_trading_fees(self):
        trader = self.trader()
        self.dip(trader)
        position = trader.open["Kraken:BTC"]
        entry = position["entry_price"]
        report = trader.step(self.quote("Kraken:BTC", entry * 1.02), now=1_300.0)
        # 2 € gross, 10 bp buy fee, +2 % price, 2 bp spread, 10 bp sell fee.
        expected = 2.0 * (1 - 0.001) * 1.02 * 0.9999 * (1 - 0.001) - 2.0
        self.assertAlmostEqual(report["closed"][0]["pnl_eur"], expected, places=4)
        self.assertAlmostEqual(trader.stats()["realized_eur"], expected, places=4)
        self.assertGreater(trader.fees_eur, 0.002)

    def test_reset_requires_the_exact_phrase(self):
        trader = self.trader()
        trader.kill("Test")
        with self.assertRaises(ValueError):
            trader.reset("MIKRO")
        snapshot = trader.reset(CONFIRM_RESET)
        self.assertFalse(snapshot["halted"])
        self.assertIsNone(snapshot["halt_reason"])

    def test_state_survives_a_restart(self):
        trader = self.trader(kill_drawdown_pct=4.0)
        self.dip(trader)
        trader.kill("Neustart-Test")
        peak = trader.peak_equity
        restored = MicroTrader(self.account, config=trader.config,
                              state_path=self.dir / "state.json")
        self.assertTrue(restored.halted)
        self.assertEqual(restored.halt_reason, "Neustart-Test")
        self.assertIn("Kraken:BTC", restored.open)
        self.assertAlmostEqual(restored.peak_equity, peak, places=6)
        state = json.loads((self.dir / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["version"], 1)

    def test_stop_persists_but_keeps_the_book(self):
        trader = self.trader()
        self.dip(trader)
        trader.stop()
        self.assertFalse(trader.active)
        self.assertEqual(trader.step(self.quote("Kraken:BTC", 900.0), now=1_400.0)["opened"], [])
        again = MicroTrader(self.account, config=trader.config,
                           state_path=self.dir / "state.json")
        self.assertFalse(again.active)
        self.assertIn("Kraken:BTC", again.open)

    # ------------------------------------------------------------- causality
    def test_a_later_tick_never_changes_an_earlier_decision(self):
        prices = [1_000.0 - index for index in range(24)]
        left = MicroTrader(self.fresh_account("left.db"), config=micro_config(),
                          state_path=self.dir / "left.json")
        right = MicroTrader(self.fresh_account("right.db"), config=micro_config(),
                           state_path=self.dir / "right.json")
        left.start(now=900.0)
        right.start(now=900.0)
        for index in range(16):
            quote = self.quote("Kraken:BTC", prices[index])
            self.assertEqual(left.step(quote, now=1_000.0 + index * 20.0)["ts"],
                             right.step(quote, now=1_000.0 + index * 20.0)["ts"])
            self.assertEqual(list(left.journal), list(right.journal))
        before = list(left.journal)
        counts = dict(left.counts)
        for index in range(16, 24):
            right.step(self.quote("Kraken:BTC", prices[index] - 25.0),
                       now=1_000.0 + index * 20.0)
        self.assertEqual(list(left.journal), before)
        self.assertEqual(list(right.journal)[:len(before)], before)
        self.assertEqual(left.counts, counts)

    def test_snapshot_is_paper_only_and_reports_its_limits(self):
        trader = self.trader()
        self.dip(trader)
        snapshot = trader.snapshot({"Kraken:BTC": 990.0})
        self.assertTrue(snapshot["paper_only"])
        self.assertFalse(snapshot["order_permission"])
        self.assertEqual(snapshot["mode"], "PAPER_ONLY")
        self.assertTrue(snapshot["autonomous"])
        self.assertEqual(snapshot["counts"]["open"], 1)
        self.assertIn("daily_loss_limit_pct", snapshot["config"])
        self.assertAlmostEqual(snapshot["limits"]["max_exposure_eur"], 60.0, delta=0.2)


class MicroConfigTest(unittest.TestCase):
    def test_defaults_are_small_and_bounded(self):
        config = MicroConfig()
        self.assertLessEqual(config.ticket_share, 0.05)
        self.assertLessEqual(config.max_ticket_eur, 50.0)
        self.assertLessEqual(config.daily_loss_limit_pct, 10.0)

    def test_unknown_and_invalid_fields_are_rejected(self):
        with self.assertRaises(ValueError):
            MicroConfig.from_mapping({"autostart": True})
        with self.assertRaises(ValueError):
            MicroConfig(max_positions=0)
        with self.assertRaises(ValueError):
            MicroConfig(max_spread_bps=0.0)
        with self.assertRaises(ValueError):
            MicroConfig(min_samples=30, window=20)
        with self.assertRaises(ValueError):
            MicroConfig(quote="GBP")

    def test_mapping_round_trip(self):
        config = MicroConfig.from_mapping({"ticket_share": 0.01, "max_positions": 8,
                                           "kill_drawdown_pct": 6.0})
        self.assertEqual(config.ticket_share, 0.01)
        self.assertEqual(config.max_positions, 8)
        self.assertEqual(config.kill_drawdown_pct, 6.0)


if __name__ == "__main__":
    unittest.main()
