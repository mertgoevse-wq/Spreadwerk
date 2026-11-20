import unittest

from strategy_bars import cusum_filter, dollar_bars


class CusumTest(unittest.TestCase):
    def test_threshold_controls_event_count(self):
        prices = [100 * (1.01 ** index) for index in range(60)]
        fine = cusum_filter(prices, 100)
        coarse = cusum_filter(prices, 500)
        self.assertTrue(fine)
        self.assertGreater(len(fine), len(coarse))
        self.assertEqual(fine, sorted(set(fine)))

    def test_cusum_is_causal_and_rejects_bad_input(self):
        prices = [100, 101, 103, 104, 102, 101, 103, 106]
        events = cusum_filter(prices, 200)
        self.assertTrue(all(1 <= index < len(prices) for index in events))
        with self.assertRaises(ValueError):
            cusum_filter([100], 100)
        with self.assertRaises(ValueError):
            cusum_filter([100, -1], 100)


class DollarBarsTest(unittest.TestCase):
    def test_notional_threshold_shapes_the_bars(self):
        trades = [(index, 100 + index, 10) for index in range(30)]
        bars = dollar_bars(trades, threshold_quote=3_000)
        self.assertGreater(len(bars), 1)
        self.assertTrue(all(bar["notional"] >= 3_000 for bar in bars[:-1]))
        self.assertEqual(sum(bar["trades"] for bar in bars), len(trades))
        self.assertEqual(bars[0]["open"], 100)
        self.assertEqual(bars[0]["high"], max(bar["high"] for bar in bars[:1]))

    def test_last_partial_bar_is_marked(self):
        bars = dollar_bars([(0, 100, 1), (1, 101, 1)], threshold_quote=10_000)
        self.assertEqual(len(bars), 1)
        self.assertTrue(bars[0]["partial"])
        with self.assertRaises(ValueError):
            dollar_bars([(0, 0, 1)], 100)


if __name__ == "__main__":
    unittest.main()
