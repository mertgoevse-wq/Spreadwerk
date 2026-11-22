import json
from tempfile import TemporaryDirectory
from unittest import TestCase

import maker_execution as me
from tools.orderbook_capture import capture, prune_snapshots


def book(ts, *, bid=100.0, ask=100.2, pair_ts=None, leg_ts=None, skew_ms=None):
    row = {"ts": ts, "bid": bid, "ask": ask, "bid_size": 2.0, "ask_size": 2.0}
    if pair_ts is not None:
        row.update(pair_id=f"pair-{pair_ts}", pair_ts=pair_ts, leg_ts=leg_ts or ts,
                   skew_ms=skew_ms or 0)
    return row


class PairingTest(TestCase):
    def test_shared_pair_metadata_is_used_before_timestamps(self):
        pairs, stats = me.pair_snapshots(
            [book(1000, pair_ts=1000, skew_ms=12)],
            [book(1012, pair_ts=1000, skew_ms=12)],
        )
        self.assertEqual(len(pairs), 1)
        self.assertEqual(stats["median_skew_ms"], 12.0)
        self.assertTrue(stats["same_moment"])

    def test_pair_outlier_is_excluded_and_counted(self):
        pairs, stats = me.pair_snapshots(
            [book(1000, pair_ts=1000, skew_ms=15_000)],
            [book(1000, pair_ts=1000, skew_ms=15_000)],
        )
        self.assertEqual(pairs, [])
        self.assertEqual(stats["outliers"], 1)
        self.assertFalse(stats["same_moment"])

    def test_old_rows_fall_back_to_nearest_timestamp(self):
        pairs, stats = me.pair_snapshots([book(1000)], [book(1100)])
        self.assertEqual(len(pairs), 1)
        self.assertEqual(stats["max_skew_ms"], 100.0)
        self.assertTrue(stats["same_moment"])

    def test_mismatched_pair_metadata_never_falls_back_to_timestamps(self):
        pairs, stats = me.pair_snapshots(
            [book(1000, pair_ts=1000)],
            [book(1000, pair_ts=2000)],
        )
        self.assertEqual(pairs, [])
        self.assertEqual(stats["outliers"], 0)
        self.assertEqual(stats["coverage"], 0.0)
        self.assertFalse(stats["same_moment"])

    def test_one_unpaired_leg_disables_the_timestamp_fallback(self):
        pairs, stats = me.pair_snapshots(
            [book(1000, pair_ts=1000)],
            [book(1000)],
        )
        self.assertEqual(pairs, [])
        self.assertFalse(stats["same_moment"])

    def test_skew_beyond_budget_is_not_treated_as_the_same_moment(self):
        pairs, stats = me.pair_snapshots([book(1000)], [book(2000)],
                                         max_skew_ms=500)
        self.assertEqual(pairs, [])
        self.assertFalse(stats["same_moment"])

    def test_paired_capture_writes_both_legs_with_one_pair_id(self):
        def fetch(url):
            return {"bidPrice": "100", "askPrice": "100.2",
                    "bidQty": "2", "askQty": "2"}

        with TemporaryDirectory() as tmp:
            result = capture(tmp, symbols=("BTCUSDT",), markets=("spot", "perp"),
                             seconds=0.55, interval=0.25, fetch=fetch)
            spot = me.load_snapshots(tmp, "BTCUSDT", "spot")
            perp = me.load_snapshots(tmp, "BTCUSDT", "perp")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(len(spot), len(perp))
        self.assertGreaterEqual(len(spot), 1)
        self.assertEqual(spot[0]["pair_id"], perp[0]["pair_id"])
        self.assertEqual(spot[0]["pair_ts"], perp[0]["pair_ts"])
        self.assertIn("skew_ms", spot[0])
        self.assertIn("leg_sent_ts", spot[0])
        self.assertLessEqual(spot[0]["leg_sent_ts"], spot[0]["leg_ts"])
        self.assertGreaterEqual(result["pairs"], 1)

    def test_review_requires_alignment_for_the_budget(self):
        with TemporaryDirectory() as tmp:
            for market, ts in (("spot", 0), ("perp", 100_000)):
                path = me.snapshot_path(tmp, "BTCUSDT", market)
                path.parent.mkdir(parents=True, exist_ok=True)
                rows = [book(ts + i * 1000, bid=100.0, ask=100.02)
                        for i in range(40)]
                path.write_text("\n".join(json.dumps(row) for row in rows),
                                encoding="utf-8")
            result = me.review(tmp, ("BTCUSDT",), maker_fee_spot_bps=2,
                               maker_fee_perp_bps=2)
        self.assertEqual(result["measured"], 1)
        self.assertFalse(result["legs_within_5bp"])
        self.assertFalse(result["alignment"]["same_moment"])

    def test_prune_keeps_recent_rows_and_bounds_the_recorder(self):
        now = 1_700_000_000
        with TemporaryDirectory() as tmp:
            path = me.snapshot_path(tmp, "BTCUSDT", "spot")
            path.parent.mkdir(parents=True, exist_ok=True)
            rows = [book(int((now - 40 * 86_400) * 1000)), book(now * 1000)]
            path.write_text("\n".join(json.dumps(row) for row in rows) + "\n",
                            encoding="utf-8")
            removed = prune_snapshots(
                tmp, symbols=("BTCUSDT",), markets=("spot",),
                keep_days=30, now=lambda: now,
            )
            kept = me.load_snapshots(tmp, "BTCUSDT", "spot")
        self.assertEqual(removed["BTCUSDT-spot"], 1)
        self.assertEqual(len(kept), 1)
