from datetime import UTC, datetime
from tempfile import TemporaryDirectory
from unittest import TestCase

import funding_cross_section as fcs
from funding_carry import _date
from model_features import Bar

DAY = 86_400_000
START = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp() * 1000)


def frame(symbol, rate, *, count=300, price=100.0, funding_days=None):
    bars = [Bar(START + i * DAY, START + (i + 1) * DAY, price, price, price,
                price, 10.0) for i in range(count)]
    by_day = {_date(bar.start): bar for bar in bars}
    points = [{"ts": START + i * 8 * 3_600_000, "rate": rate, "mark": price}
              for i in range(count * 3)]
    if funding_days is not None:
        cutoff = START + funding_days * DAY
        points = [point for point in points if point["ts"] < cutoff]
    daily = {}
    for point in points:
        day = _date(point["ts"])
        daily[day] = daily.get(day, 0.0) + point["rate"]
    return {"symbol": symbol, "spot": by_day, "perp": by_day,
            "days": sorted(by_day), "funding": daily,
            "funding_points": points, "fresh": True}


class FundingCrossSectionTests(TestCase):
    def test_it_longs_the_lowest_and_shorts_the_highest_rate(self):
        frames = [frame("HIGH", 0.0005), frame("MID", 0.0001), frame("LOW", 0.0)]
        result = fcs.evaluate_cross_section(frames, costs_bps=1, hold_days=14,
                                            lookback_days=5, min_trades=4)
        self.assertEqual(result["status"], "measured")
        self.assertGreater(result["full"]["trades"], 0)
        self.assertEqual(result["trades"][0]["high"], "HIGH")
        self.assertEqual(result["trades"][0]["low"], "LOW")
        self.assertGreater(result["trades"][0]["funding_pct"], 0)
        self.assertGreater(result["trades"][0]["borrow_pct"], 0)
        self.assertGreater(result["full"]["mean_net_pct"], 0)
        self.assertTrue(result["candidate"])
        self.assertFalse(result["promotion_allowed"])

    def test_the_ranking_follows_the_funding_data(self):
        frames = [frame("A", 0.0001), frame("B", 0.0005), frame("C", 0.0)]
        result = fcs.evaluate_cross_section(frames, costs_bps=1, hold_days=7,
                                            lookback_days=3, min_trades=2)
        self.assertEqual(result["trades"][0]["high"], "B")
        self.assertEqual(result["trades"][0]["low"], "C")

    def test_all_positive_funding_has_no_low_leg(self):
        frames = [frame("A", 0.0002), frame("B", 0.0003), frame("C", 0.0004)]
        result = fcs.evaluate_cross_section(frames, costs_bps=1)
        self.assertEqual(result["trades"], [])
        self.assertFalse(result["candidate"])

    def test_two_markets_are_not_a_cross_section(self):
        result = fcs.evaluate_cross_section([frame("A", 0.0005), frame("B", 0.0)])
        self.assertEqual(result["status"], "insufficient_data")
        self.assertFalse(result["candidate"])

    def test_sparse_funding_blocks_the_candidate(self):
        frames = [frame("HIGH", 0.0005, funding_days=60),
                  frame("MID", 0.0001), frame("LOW", 0.0)]
        result = fcs.evaluate_cross_section(frames, costs_bps=1, min_trades=4)
        self.assertLess(result["funding_coverage"], 0.9)
        self.assertFalse(result["candidate"])

    def test_borrow_cost_reduces_the_net_result(self):
        frames = [frame("HIGH", 0.0005), frame("MID", 0.0001), frame("LOW", 0.0)]
        free = fcs.evaluate_cross_section(frames, costs_bps=1, borrow_bps_annual=0)
        paid = fcs.evaluate_cross_section(frames, costs_bps=1, borrow_bps_annual=100)
        self.assertGreater(free["trades"][0]["net_pct"],
                           paid["trades"][0]["net_pct"])
        self.assertAlmostEqual(free["trades"][0]["net_pct"]
                               - paid["trades"][0]["net_pct"], 0.0384, places=3)

    def test_review_does_not_invent_markets(self):
        with TemporaryDirectory() as tmp:
            result = fcs.review_cross_section(
                tmp, symbols=("AUSDT", "BUSDT", "CUSDT"),
                fetch=lambda _url: (_ for _ in ()).throw(OSError("offline")))
        self.assertEqual(result["status"], "insufficient_data")
        self.assertEqual(result["candidate_count"], 0)
        self.assertFalse(result["promotion_allowed"])
        self.assertIn("AUSDT", result["errors"])