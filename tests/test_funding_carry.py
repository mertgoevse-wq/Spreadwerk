import json
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import funding_carry as fc
from model_features import Bar


DAY = 86_400_000
START = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp() * 1000)


def bars(count=300, price=100.0):
    return [Bar(START + i * DAY, START + (i + 1) * DAY, price, price,
                price, price, 1_000.0) for i in range(count)]


def funding(count=1000, rate=0.0001):
    return [
        {"ts": START + i * 8 * 3_600_000, "rate": rate, "mark": 100.0}
        for i in range(count)
    ]


class FundingCarryTests(TestCase):
    def test_positive_funding_produces_net_carry_after_four_fee_legs(self):
        result = fc.evaluate_market(bars(), bars(), funding(), costs_bps=10,
                                    hold_days=14, lookback_days=5,
                                    entry_bps=0.5, min_trades=4)
        self.assertEqual(result["status"], "measured")
        self.assertGreater(result["full"]["trades"], 0)
        self.assertGreater(result["full"]["mean_net_pct"], 0)
        first = result["trades"][0]
        self.assertGreater(first["funding_pct"], first["fees_pct"])
        self.assertAlmostEqual(first["net_pct"],
                               first["funding_pct"] + first["basis_pct"] - first["fees_pct"],
                               places=4)
        self.assertFalse(result["promotion_allowed"])

    def test_negative_funding_does_not_enter(self):
        result = fc.evaluate_market(bars(), bars(), funding(rate=-0.0001),
                                    entry_bps=0.5)
        self.assertEqual(result["full"]["trades"], 0)
        self.assertFalse(result["candidate"])

    def test_signal_uses_only_funding_available_at_the_close(self):
        base = fc.evaluate_market(bars(), bars(), funding(), hold_days=7)
        changed = funding()
        # Corrupt only future funding after the first entry.  The first trade
        # must not change because its signal was already fixed.
        first_exit = base["trades"][0]["exit"]
        cut_ts = int(datetime.fromisoformat(first_exit).replace(tzinfo=UTC).timestamp() * 1000)
        for point in changed:
            if point["ts"] >= cut_ts:
                point["rate"] = -0.01
        altered = fc.evaluate_market(bars(), bars(), changed, hold_days=7)
        self.assertEqual(base["trades"][0]["entry"], altered["trades"][0]["entry"])
        self.assertEqual(base["trades"][0]["funding_rate_sum"],
                         altered["trades"][0]["funding_rate_sum"])

    def test_basis_change_is_included_and_can_offset_funding(self):
        spot = bars(price=100.0)
        # The short perp leg rises relative to spot: a real basis loss.
        perp = [Bar(bar.start, bar.end, 100.0 + index * 0.1,
                    100.0 + index * 0.1, 100.0 + index * 0.1,
                    100.0 + index * 0.1, bar.volume)
                for index, bar in enumerate(bars(price=100.0))]
        result = fc.evaluate_market(spot, perp, funding(rate=0.00001),
                                    costs_bps=10, entry_bps=0.0)
        self.assertTrue(result["trades"])
        self.assertLess(result["trades"][0]["basis_pct"], 0)
        self.assertLess(result["trades"][0]["net_pct"], result["trades"][0]["funding_pct"])

    def test_parser_rejects_bad_prices_and_duplicate_funding(self):
        rows = [
            [START, "100", "101", "99", "100", "10"],
            [START, "100", "101", "99", "100", "11"],
            [START + DAY, "0", "1", "1", "1", "10"],
        ]
        parsed = fc._parse_bars(rows)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0].volume, 11)
        points = fc._parse_funding([
            {"fundingTime": START, "fundingRate": "0.0001", "markPrice": "100"},
            {"fundingTime": START, "fundingRate": "0.0002", "markPrice": "100"},
            {"fundingTime": START + 1, "fundingRate": "nan"},
        ])
        self.assertEqual(len(points), 1)
        self.assertAlmostEqual(points[0]["rate"], 0.0002)

    def test_cache_round_trip_and_stale_fallback(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "global" / "funding" / "BTCUSDT.json"
            path.parent.mkdir(parents=True)
            payload = {
                "source": "test", "symbol": "BTCUSDT",
                "fetched_at": "2024-01-02T00:00:00+00:00",
                "spot": [[START, "100", "100", "100", "100", "1"]],
                "perp": [[START, "100", "100", "100", "100", "1"]],
                "funding": [[START, "0.0001", "100"]],
            }
            path.write_text(json.dumps(payload), encoding="utf-8")
            loaded = fc.load_market(tmp, "BTCUSDT", refresh=True,
                                    fetch=lambda _url: (_ for _ in ()).throw(OSError("offline")),
                                    end_ms=START + 30 * DAY)
            self.assertFalse(loaded["fresh"])
            self.assertEqual(loaded["cache"], "stale")
            self.assertEqual(len(fc._bars_from_cache(loaded, "spot")), 1)
            self.assertEqual(len(fc._funding_from_cache(loaded)), 1)

    def test_review_reports_errors_instead_of_inventing_data(self):
        with TemporaryDirectory() as tmp:
            result = fc.review(tmp, symbols=("BTCUSDT",),
                               fetch=lambda _url: (_ for _ in ()).throw(OSError("offline")))
        self.assertEqual(result["status"], "insufficient_data")
        self.assertEqual(result["candidate_count"], 0)
        self.assertIn("BTCUSDT", result["errors"])
        self.assertFalse(result["promotion_allowed"])
