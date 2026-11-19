import unittest

from strategy_risk import assess, correlation, correlation_gate, kill_line
from strategy_validation import neighbor_test, triple_barrier


class KillLineTest(unittest.TestCase):
    def test_line_scales_with_tested_drawdown(self):
        self.assertEqual(kill_line(2), 5.0)
        self.assertEqual(kill_line(10), 20.0)

    def test_kill_on_drawdown_correlation_or_losing_sample(self):
        self.assertEqual(assess(tested_drawdown_pct=10, live_drawdown_pct=21,
                                live_trades=5, live_pnl_eur=1)["status"], "KILL")
        self.assertEqual(assess(tested_drawdown_pct=10, live_drawdown_pct=2,
                                live_trades=5, live_pnl_eur=1, correlation=0.61)["status"], "KILL")
        self.assertEqual(assess(tested_drawdown_pct=10, live_drawdown_pct=2,
                                live_trades=30, live_pnl_eur=-1)["status"], "KILL")
        self.assertEqual(assess(tested_drawdown_pct=10, live_drawdown_pct=2,
                                live_trades=30, live_pnl_eur=1)["status"], "KEEP")

    def test_correlation_gate_rejects_clones(self):
        base = [1, 2, 3, 4, 5]
        result = correlation_gate({"a": base, "clone": [2, 4, 6, 8, 10],
                                   "other": [5, 1, 4, 2, 3]})
        self.assertEqual(result["accepted"], ["a", "other"])
        self.assertEqual(result["rejected"][0]["strategy"], "clone")
        self.assertAlmostEqual(correlation(base, base), 1.0)


class TripleBarrierTest(unittest.TestCase):
    def test_target_stop_and_time_barrier(self):
        self.assertEqual(triple_barrier(100, [101], [99], [100],
                                        target_bps=50, stop_bps=50, max_bars=1), ("BUY", 1))
        self.assertEqual(triple_barrier(100, [100], [99], [99],
                                        target_bps=50, stop_bps=50, max_bars=1), ("SELL", 1))
        self.assertEqual(triple_barrier(100, [100.2], [99.8], [100],
                                        target_bps=50, stop_bps=50, max_bars=1), ("HOLD", 1))

    def test_neighbor_stability(self):
        self.assertTrue(neighbor_test(10, [8, 9, 7])["passed"])
        self.assertFalse(neighbor_test(5, [10, 9, 8])["passed"])
        with self.assertRaises(ValueError):
            neighbor_test(1, [])


if __name__ == "__main__":
    unittest.main()
