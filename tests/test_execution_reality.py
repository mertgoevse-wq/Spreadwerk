from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta

from execution_reality import (FxConverter, audit, calendar_issues, execution_costs,
                               impact_bps)
from global_markets import BY_SYMBOL
from model_features import Bar

START = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp())


def bars(closes, *, volume=1_000, start=START):
    return [Bar(start + index * 86_400, start + (index + 1) * 86_400,
                close, close * 1.01, close * 0.99, close, volume)
            for index, close in enumerate(closes)]


class ConversionTests(unittest.TestCase):
    def test_eur_is_unchanged(self):
        source = bars([10, 11, 12])
        converter = FxConverter(lambda symbol: [])
        self.assertIs(converter.convert(source, "EUR", "Aktien Europa"), source)

    def test_fx_instruments_keep_their_quote_series(self):
        source = bars([1.1, 1.2])
        converter = FxConverter(lambda symbol: [])
        self.assertIs(converter.convert(source, "USD", "Devisen"), source)

    def test_usd_uses_the_previous_fx_close_not_the_same_day(self):
        fx = bars([2.0, 2.0, 4.0], start=START)
        asset = bars([100, 100, 100], start=START)
        converter = FxConverter(lambda symbol: fx if symbol == "EURUSD=X" else [])
        converted = converter.convert(asset, "USD", "Aktien USA")
        self.assertIsNotNone(converted)
        # The first asset day has no earlier FX close.  Day 2 must use day 1's
        # 2.0 close, never day 2's 4.0 close.
        self.assertEqual(len(converted), 2)
        self.assertEqual(converted[0].close, 50.0)
        self.assertEqual(converted[1].close, 50.0)

    def test_missing_fx_rate_drops_the_bar(self):
        fx = bars([2.0], start=START)
        asset = bars([100, 100], start=START)
        converter = FxConverter(lambda symbol: fx if symbol == "EURUSD=X" else [])
        converted = converter.convert(asset, "USD", "Aktien USA")
        self.assertEqual(len(converted), 1)
        self.assertEqual(converted[0].close, 50.0)

    def test_a_rate_older_than_four_days_is_dropped_not_reused(self):
        fx = bars([2.0], start=START)
        fresh = bars([100], start=START + 4 * 86_400)
        stale = bars([100], start=START + 5 * 86_400)
        converter = FxConverter(lambda symbol: fx if symbol == "EURUSD=X" else [])
        self.assertEqual(len(converter.convert(fresh, "USD", "Aktien USA")), 1)
        self.assertIsNone(converter.convert(stale, "USD", "Aktien USA"))

    def test_danish_krone_uses_the_written_erm_peg(self):
        asset = bars([746, 746])
        converter = FxConverter(lambda symbol: [])
        converted = converter.convert(asset, "DKK", "Aktien Europa")
        self.assertEqual(converted[0].close, 100.0)

    def test_unknown_currency_is_not_converted(self):
        converter = FxConverter(lambda symbol: [])
        self.assertIsNone(converter.convert(bars([10]), "HKD", "Indizes"))


class CostTests(unittest.TestCase):
    def test_impact_falls_with_traded_value(self):
        thin = bars([10] * 70, volume=1_000)
        deep = bars([10] * 70, volume=100_000_000)
        self.assertGreater(impact_bps(thin), impact_bps(deep))

    def test_crypto_pays_more_than_a_us_megacap(self):
        source = bars([10] * 70, volume=10_000_000)
        us = execution_costs(BY_SYMBOL["NVDA"], source)
        crypto = execution_costs(BY_SYMBOL["BTC-USD"], source)
        self.assertGreater(crypto.slippage_bps, us.slippage_bps)
        self.assertEqual(us.fee_bps, 10.0)

    def test_calendar_flags_a_weekend_bar(self):
        saturday = int(datetime(2024, 1, 6, tzinfo=UTC).timestamp())
        source = bars([10, 11], start=saturday)
        issues = calendar_issues(source)
        self.assertEqual(issues["weekend_bars"], 2)
        self.assertFalse(issues["calendar_ok"])


class AuditTests(unittest.TestCase):
    def test_audit_names_the_open_survivorship_gap(self):
        report = audit({"NVDA": (bars([100] * 70, volume=10_000_000), {})})
        self.assertEqual(report["markets"], 1)
        self.assertTrue(report["survivorship_bias"])
        self.assertIn("nicht im heutigen Katalog", report["delisted_titles"])
        self.assertEqual(report["orders"], 0)
        self.assertIn("adjustierten", report["dividends"])

    def test_fx_weekend_bars_are_allowed_but_a_long_gap_is_not(self):
        friday = int(datetime(2024, 1, 5, tzinfo=UTC).timestamp())
        source = bars([1.1, 1.1, 1.1], start=friday)
        source.append(Bar(source[-1].end + 8 * 86_400, source[-1].end + 9 * 86_400,
                          1.1, 1.11, 1.09, 1.1, 1_000))
        issues = calendar_issues(source, "Devisen")
        self.assertGreater(issues["weekend_bars"], 0)
        self.assertFalse(issues["calendar_ok"])
        self.assertGreater(issues["max_gap_days"], 3)

    def test_gap_over_one_week_is_reported(self):
        source = bars([10, 11])
        source.append(Bar(source[-1].end + 12 * 86_400, source[-1].end + 13 * 86_400,
                          12, 12.1, 11.9, 12, 1_000))
        issues = calendar_issues(source)
        self.assertFalse(issues["calendar_ok"])
        self.assertGreater(issues["max_gap_days"], 7)


if __name__ == "__main__":
    unittest.main()
