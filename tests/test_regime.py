"""Tests for the causal regime classifier and the live BUY gate."""
import unittest

from regime import classify_regime, gate_signal


class RegimeTests(unittest.TestCase):
    def test_needs_history(self):
        self.assertEqual(classify_regime([100, 101, 102])["trend"], "unknown")

    def test_rising_prices_are_uptrend(self):
        prices = [100 + index * 0.2 for index in range(120)]
        regime = classify_regime(prices)
        self.assertEqual(regime["trend"], "up")
        self.assertGreater(regime["size_multiplier"], 0)

    def test_falling_prices_are_downtrend_and_size_down(self):
        prices = [150 - index * 0.25 for index in range(120)]
        regime = classify_regime(prices)
        self.assertEqual(regime["trend"], "down")
        self.assertLessEqual(regime["size_multiplier"], 0.5)

    def test_flat_prices_are_range(self):
        prices = [100 + (0.01 if index % 2 else -0.01) for index in range(120)]
        self.assertEqual(classify_regime(prices)["trend"], "range")

    def test_volatility_spike_is_high(self):
        calm = [100 + 0.01 * ((index % 5) - 2) for index in range(120)]
        spike = calm + [100 * (1 + (0.08 if index % 2 else -0.08)) for index in range(30)]
        self.assertEqual(classify_regime(spike)["volatility"], "high")

    def test_buy_is_blocked_in_downtrend(self):
        self.assertEqual(gate_signal("BUY", {"trend": "down"}), ("HOLD", "regime_down"))
        self.assertEqual(gate_signal("SELL", {"trend": "down"}), ("SELL", None))
        self.assertEqual(gate_signal("BUY", {"trend": "up"}), ("BUY", None))


if __name__ == "__main__":
    unittest.main()
