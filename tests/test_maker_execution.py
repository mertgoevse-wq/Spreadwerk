import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import funding_carry as fc
import maker_execution as me
from model_features import Bar

DAY = 86_400_000
START = 1_704_067_200_000


def snap(ts, bid, ask, bid_size=10.0, ask_size=10.0):
    return {"ts": ts, "bid": bid, "ask": ask,
            "bid_size": bid_size, "ask_size": ask_size}


class MakerExecutionTests(TestCase):
    def test_a_touch_is_not_a_fill(self):
        result = me.simulate_fill([snap(0, 99.9, 100.1), snap(1000, 99.9, 100.1)], "buy")
        self.assertFalse(result["filled"])
        self.assertEqual(result["reason"], "no_fill")

    def test_a_cleared_level_fills_with_adverse_selection(self):
        result = me.simulate_fill(
            [snap(0, 100.0, 100.2), snap(1000, 99.9, 100.1)], "buy", adverse_bps=2)
        self.assertTrue(result["filled"])
        self.assertEqual(result["reason"], "through")
        self.assertAlmostEqual(result["fill_price"], 100.0 * (1 - 0.0002), places=6)
        self.assertGreater(result["waited_s"], 0)

    def test_queue_share_changes_the_fill_decision(self):
        rows = [snap(0, 100.0, 100.2, bid_size=10.0),
                snap(1000, 100.0, 100.2, bid_size=4.0)]
        self.assertFalse(me.simulate_fill(rows, "buy", queue_share=1.0)["filled"])
        self.assertTrue(me.simulate_fill(rows, "buy", queue_share=0.5)["filled"])

    def test_sell_side_is_symmetric(self):
        result = me.simulate_fill(
            [snap(0, 99.8, 100.0), snap(1000, 100.0, 100.1)], "sell", adverse_bps=1)
        self.assertTrue(result["filled"])
        self.assertGreater(result["fill_price"], 100.0)

    def test_invalid_snapshots_are_dropped_and_duplicates_use_the_last(self):
        rows = [snap(0, 100.0, 100.2), snap(0, 100.1, 100.3),
                snap(1000, 0, 0), snap(2000, 101.0, 100.0)]
        parsed = me.parse_snapshots(rows)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["bid"], 100.1)

    def test_measure_reports_spread_and_fill_rate(self):
        rows = [snap(i * 1000, 100.0, 100.2, bid_size=max(0.1, 10 - i))
                for i in range(30)]
        result = me.measure_snapshots(rows, queue_share=0.5, max_wait_s=30)
        self.assertGreater(result["median_spread_bps"], 0)
        self.assertGreater(result["fill_rate"], 0)
        self.assertIsNotNone(result["median_wait_s"])

    def test_review_does_not_invent_snapshots(self):
        with TemporaryDirectory() as tmp:
            result = me.review(tmp, ("BTCUSDT",))
        self.assertEqual(result["status"], "insufficient_data")
        self.assertFalse(result["legs_within_5bp"])
        self.assertIn("BTCUSDT", result["errors"])
        self.assertFalse(result["promotion_allowed"])

    def test_review_measures_local_snapshots_and_budget(self):
        with TemporaryDirectory() as tmp:
            for market in ("spot", "perp"):
                path = me.snapshot_path(tmp, "BTCUSDT", market)
                path.parent.mkdir(parents=True, exist_ok=True)
                rows = [snap(i * 1000, 100.0, 100.02, bid_size=max(0.1, 10 - i))
                        for i in range(40)]
                path.write_text("\n".join(json.dumps(row) for row in rows),
                                encoding="utf-8")
            result = me.review(tmp, ("BTCUSDT",), maker_fee_spot_bps=2,
                               maker_fee_perp_bps=2)
        self.assertEqual(result["status"], "measured")
        self.assertEqual(result["measured"], 1)
        self.assertTrue(result["legs_within_5bp"])
        self.assertLessEqual(result["carry_costs"]["spot_costs_bps"], 5)

    def test_capture_row_parser(self):
        from tools.orderbook_capture import snapshot_from_payload
        row = snapshot_from_payload({"bidPrice": "100", "askPrice": "100.1",
                                     "bidQty": "2", "askQty": "3"},
                                    symbol="BTCUSDT", market="spot", ts=123)
        self.assertEqual(row["ts"], 123)
        self.assertEqual(row["ask_size"], 3.0)
        self.assertIsNone(snapshot_from_payload({"bidPrice": "0"},
                                                symbol="BTCUSDT", market="spot"))

    def test_separate_spot_and_perp_costs_reach_the_fee_legs(self):
        bars = [Bar(START + i * DAY, START + (i + 1) * DAY, 100, 100, 100, 100, 10)
                for i in range(300)]
        points = [{"ts": START + i * 8 * 3_600_000, "rate": 0.0001, "mark": 100}
                  for i in range(900)]
        result = fc.evaluate_market(bars, bars, points, spot_costs_bps=2,
                                    perp_costs_bps=2, entry_bps=0.0, min_trades=1)
        self.assertEqual(result["trades"][0]["fees_pct"], 0.08)
        self.assertEqual(result["costs_bps_per_leg_side"], 2.0)
        self.assertEqual(result["spot_costs_bps"], 2.0)

    def test_capture_skips_bad_payloads_and_writes_jsonl(self):
        from tools.orderbook_capture import capture
        pages = iter([{"bidPrice": "100", "askPrice": "100.2", "bidQty": "1", "askQty": "1"},
                      {}, {"bidPrice": "100", "askPrice": "100.2", "bidQty": "1", "askQty": "1"}])
        with TemporaryDirectory() as tmp:
            result = capture(tmp, symbols=("BTCUSDT",), markets=("spot",),
                             seconds=0.6, interval=0.3, fetch=lambda _url: next(pages, {}))
            rows = me.load_snapshots(tmp, "BTCUSDT", "spot")
        self.assertEqual(result["status"], "complete")
        self.assertGreaterEqual(len(rows), 1)
        self.assertTrue(all(row["ask"] > row["bid"] for row in rows))