from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import execution_reality as reality
from cost_calibration import (apply_to_execution, calibrate_fills, calibrate_quotes,
                              effective_half_spread_bps, half_spread_bps,
                              load_calibration, save_calibration)


class SpreadMathTests(unittest.TestCase):
    def test_quoted_half_spread(self):
        self.assertAlmostEqual(half_spread_bps(99.98, 100.02), 2.0, places=4)

    def test_invalid_quotes_return_none(self):
        self.assertIsNone(half_spread_bps(0, 100))
        self.assertIsNone(half_spread_bps(101, 100))
        self.assertIsNone(half_spread_bps("a", 100))

    def test_buy_pays_the_ask_and_sell_receives_the_bid(self):
        self.assertAlmostEqual(effective_half_spread_bps(100.02, 100.0, "BUY"), 2.0, places=4)
        self.assertAlmostEqual(effective_half_spread_bps(99.98, 100.0, "SELL"), 2.0, places=4)
        self.assertIsNone(effective_half_spread_bps(100, 100, "HOLD"))


class CalibrationTests(unittest.TestCase):
    def test_quote_medians_ignore_a_single_crossed_quote(self):
        rows = [{"category": "Aktien USA", "symbol": "AAA", "bid": 100, "ask": 100.02}
                for _ in range(25)]
        rows.append({"category": "Aktien USA", "symbol": "AAA", "bid": 101, "ask": 100})
        result = calibrate_quotes(rows)
        # A 2 bp full spread is a 1 bp half-spread.
        self.assertAlmostEqual(result["spreads_bps"]["Aktien USA"], 1.0, places=3)

    def test_too_few_quotes_do_not_create_a_category(self):
        rows = [{"category": "Krypto", "symbol": "BTC", "bid": 10, "ask": 11}]
        self.assertEqual(calibrate_quotes(rows)["categories"], 0)

    def test_fills_worse_than_mid_are_counted_better_than_mid_ignored(self):
        rows = [{"category": "Krypto", "symbol": "BTC", "price": 10.1, "mid": 10.0,
                 "side": "BUY"} for _ in range(20)]
        rows += [{"category": "Krypto", "symbol": "BTC", "price": 9.0, "mid": 10.0,
                  "side": "BUY"} for _ in range(20)]
        result = calibrate_fills(rows)
        self.assertGreater(result["spreads_bps"]["Krypto"], 0)

    def test_save_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            calibration = {"spreads_bps": {"Aktien USA": 2.5}, "symbols_bps": {},
                           "quotes": 100, "method": "test"}
            save_calibration(temp, calibration, source="unit-test")
            loaded = load_calibration(temp)
            self.assertEqual(loaded["spreads_bps"]["Aktien USA"], 2.5)
            self.assertEqual(loaded["source"], "unit-test")

    def test_broken_calibration_is_not_activated(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertIsNone(load_calibration(Path(temp)))
            result = apply_to_execution(temp)
            self.assertFalse(result["active"])
            self.assertEqual(reality.SPREAD_SOURCE, "static_model")


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(reality.reset_spread_model)

    def test_calibration_replaces_only_named_categories(self):
        reality.use_spread_model({"Krypto": 25.0}, "measured")
        self.assertEqual(reality.ACTIVE_SPREAD_BPS["Krypto"], 25.0)
        self.assertEqual(reality.ACTIVE_SPREAD_BPS["Aktien USA"],
                         reality.SPREAD_BPS["Aktien USA"])
        self.assertEqual(reality.SPREAD_SOURCE, "measured")
        reality.reset_spread_model()
        self.assertEqual(reality.ACTIVE_SPREAD_BPS, reality.SPREAD_BPS)

    def test_absurd_values_are_clamped(self):
        reality.use_spread_model({"Krypto": 10_000}, "measured")
        self.assertEqual(reality.ACTIVE_SPREAD_BPS["Krypto"], 100.0)


if __name__ == "__main__":
    unittest.main()
