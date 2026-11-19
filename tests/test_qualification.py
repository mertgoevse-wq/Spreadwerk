import tempfile
import unittest
from pathlib import Path

from qualification import Qualification


def book(venue, ts, bid, ask):
    return {"venue": venue, "symbol": "BTC", "ts": ts, "bid": bid, "ask": ask,
            "bid_size": 100, "ask_size": 100, "min_base": 0.001,
            "min_quote": 5, "step": 0.001}


def frame(t, bn_bid=99.99, bn_ask=100, bv_bid=99.99, bv_ask=100):
    return [book("Binance", t, bn_bid, bn_ask), book("Bitvavo", t, bv_bid, bv_ask)]


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "qualification.db"
        self.run = Qualification(self.path)

    def test_uses_only_independently_updated_and_aligned_books(self):
        self.run.set_running(True, 100)
        self.run.update(frame(101), 101)
        self.run.update(frame(101), 102)
        self.run.update([book("Binance", 103, 99.99, 100),
                         book("Bitvavo", 101, 99.99, 100)], 103)
        self.assertEqual(self.run.snapshot()["stats"]["aligned_frames"], 1)

    def test_one_direction_moves_inventory_without_creating_a_closed_cycle(self):
        self.run.set_running(True, 100)
        self.run.update(frame(101), 101)
        for t in (102, 103, 104):
            self.run.update(frame(t, bv_bid=104, bv_ask=104.1), t)
        saved = self.run.snapshot()
        self.assertEqual(saved["account"]["trade_count"], 1)
        self.assertEqual(saved["stats"]["closed_cycles"], 0)
        self.assertGreater(saved["account"]["realized_eur"], 0)
        self.assertLess(saved["account"]["cash_eur"], 25)
        self.run.flush()
        reopened = Qualification(self.path).snapshot()
        self.assertEqual(reopened["stats"]["aligned_frames"], 4)
        self.assertTrue(reopened["running"])
        self.assertEqual(reopened["account"]["trade_count"], 1)

    def test_no_fills_before_explicit_start(self):
        self.run.update(frame(101), 101)
        self.run.update(frame(102, bv_bid=104, bv_ask=104.1), 102)
        state = self.run.snapshot()
        self.assertFalse(state["account"]["seeded"])
        self.assertEqual(state["stats"]["aligned_frames"], 0)

    def test_a_return_to_the_original_inventory_counts_as_one_cycle(self):
        self.run.set_running(True, 100)
        self.run.update(frame(101), 101)
        for t in (102, 103):
            self.run.update(frame(t, bv_bid=104, bv_ask=104.1), t)
        for t in (104, 105):
            self.run.update(frame(t, bn_bid=104, bn_ask=104.1), t)
        state = self.run.snapshot()
        self.assertEqual(state["account"]["trade_count"], 2)
        self.assertEqual(state["stats"]["closed_cycles"], 1)
        self.assertGreater(state["stats"]["closed_cycle_net_eur"], 0)
        self.assertAlmostEqual(state["advantage_eur"], state["stats"]["closed_cycle_net_eur"])
        self.assertEqual(state["cycle_hurdle_bps"], 65)
        self.assertIsInstance(state["max_drawdown_eur"], float)
        self.assertGreaterEqual(state["max_drawdown_eur"], 0.0)
