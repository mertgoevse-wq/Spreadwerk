import json
from datetime import UTC, date, datetime, timedelta
from tempfile import TemporaryDirectory
from unittest import TestCase

from carry_forward import (evaluate_candidate, load_registration, register,
                           review)
from funding_carry import DAY_MS
from model_features import Bar

START = 1_704_067_200_000


def day(index):
    return date.fromtimestamp((START + index * DAY_MS) / 1000).isoformat()


def frame(days=300, funding_rate=0.0001):
    spot, perp = {}, {}
    for index in range(days):
        start = START + index * DAY_MS
        bar = Bar(start, start + DAY_MS, 100.0, 100.0, 100.0, 100.0, 10.0)
        spot[day(index)] = bar
        perp[day(index)] = Bar(start, start + DAY_MS, 100.0, 100.0, 100.0, 100.0, 10.0)
    points = [
        {"ts": START + index * DAY_MS + hour * 3_600_000,
         "rate": funding_rate, "mark": 100.0}
        for index in range(days) for hour in (8, 16, 24)
    ]
    return {"spot": spot, "perp": perp, "days": sorted(spot),
            "funding": {day(index): funding_rate * 3 for index in range(days)},
            "funding_points": points}


def registration(start_index=200, baseline=0.05):
    return {
        "start_date": day(start_index),
        "hold_days": 14,
        "lookback_days": 5,
        "entry_bps_per_8h": 0.5,
        "min_closed_trades": 1,
        "candidates": [{"symbol": "BTCUSDT", "baseline_holdout_pct": baseline}],
        "fixed_costs": {"spot_total_bps": 3.0, "perp_total_bps": 3.0},
        "realistic_costs": {"spot_total_bps": 8.5, "perp_total_bps": 2.8},
        "abort": {"max_drawdown_pct": 1.5, "max_consecutive_losses": 3,
                  "negative_drift_pp": -0.10, "max_stale_days": 3,
                  "min_funding_coverage": 0.9,
                  "realistic_mean_floor_pct": 0.0},
    }


class CarryForwardTest(TestCase):
    def test_entries_before_the_registration_are_not_backfilled(self):
        result = evaluate_candidate(
            frame(), symbol="BTCUSDT", start_date=day(200),
            registration=registration(), today=date.fromisoformat(day(299)),
        )
        self.assertGreater(result["closed"]["trades"], 0)
        self.assertTrue(all(trade["entry"] > day(200) for trade in result["trades"]))
        self.assertIn(result["status"], {"open", "evidence_ready"})
        self.assertFalse(result["promotion_allowed"])

    def test_realistic_fee_overlay_reduces_every_trade(self):
        result = evaluate_candidate(
            frame(), symbol="BTCUSDT", start_date=day(200),
            registration=registration(), today=date.fromisoformat(day(299)),
        )
        trade = result["trades"][0]
        self.assertAlmostEqual(trade["realistic_net_pct"],
                               trade["net_pct"] - 0.106, places=5)
        self.assertLess(result["realistic"]["mean_net_pct"],
                        result["closed"]["mean_net_pct"])

    def test_open_position_is_reported_without_counting_it_as_closed(self):
        result = evaluate_candidate(
            frame(), symbol="BTCUSDT", start_date=day(295),
            registration=registration(start_index=295),
            today=date.fromisoformat(day(299)),
        )
        self.assertEqual(result["closed"]["trades"], 0)
        self.assertIsNotNone(result["open_position"])
        self.assertEqual(result["status"], "open")

    def test_open_utc_day_is_not_used_for_entries_or_exits(self):
        result = evaluate_candidate(
            frame(), symbol="BTCUSDT", start_date=day(200),
            registration=registration(), today=date.fromisoformat(day(299)),
        )
        self.assertEqual(result["last_day"], day(298))
        self.assertTrue(all(trade["exit"] < day(299) for trade in result["trades"]))

    def test_stale_cache_aborts_instead_of_pretending_to_run(self):
        result = evaluate_candidate(
            frame(), symbol="BTCUSDT", start_date=day(200),
            registration=registration(),
            today=date.fromisoformat(day(299)) + timedelta(days=10),
        )
        self.assertIn("stale_data", result["abort_reasons"])
        self.assertEqual(result["status"], "abort")

    def test_unregistered_review_is_explicit(self):
        with TemporaryDirectory() as tmp:
            result = review(tmp)
        self.assertEqual(result["status"], "unregistered")
        self.assertFalse(result["promotion_allowed"])

    def test_registration_is_written_once_and_keeps_its_start_date(self):
        with TemporaryDirectory() as tmp:
            first = register(tmp, started_at=datetime(2026, 11, 22, tzinfo=UTC))
            second = register(tmp, started_at=datetime(2026, 12, 1, tzinfo=UTC))
            stored = load_registration(tmp)
        self.assertEqual(first["start_date"], "2026-11-22")
        self.assertEqual(second["start_date"], "2026-11-22")
        self.assertEqual(stored["fixed_costs"]["spot_total_bps"], 3.0)
        self.assertFalse(stored["promotion_allowed"])
        self.assertEqual(json.loads(json.dumps(stored))["candidates"][0]["symbol"],
                         "BTCUSDT")
