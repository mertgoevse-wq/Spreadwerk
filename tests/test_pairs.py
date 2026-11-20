import math
import unittest

from pairs import adf_tstat, cointegrated_pair_signals, engle_granger, half_life_bars, ols


def _bars(closes):
    return [type("Bar", (), {"close": value})() for value in closes]


def _uniform(seed, count):
    """Deterministic pseudo-random numbers in (0, 1)."""
    state, out = seed, []
    for _ in range(count):
        state = (1_103_515_245 * state + 12_345) % (2 ** 31)
        out.append(state / 2 ** 31)
    return out


def _random_walk(seed, count=220, step=0.01, drift=0.0):
    level, out = 100.0, []
    for draw in _uniform(seed, count):
        level *= 1 + drift + step * (draw - 0.5)
        out.append(level)
    return out


class CointegrationTest(unittest.TestCase):
    def setUp(self):
        self.first = _random_walk(7)
        noise, self.noise = 0.0, []
        for draw in _uniform(11, len(self.first)):
            noise = 0.3 * noise + 0.01 * (draw - 0.5)
            self.noise.append(noise)
        self.second = [value * math.exp(0.15 + noise) for value, noise in zip(self.first, self.noise)]

    def test_cointegrated_pair_passes_and_trades(self):
        result = engle_granger(self.first, self.second)
        self.assertTrue(result["cointegrated"], result["adf_t"])
        self.assertLess(result["adf_t"], result["critical_5pct"])
        self.assertGreater(result["beta"], 0.5)
        signals = cointegrated_pair_signals(_bars(self.first), _bars(self.second), entry=1.0)
        self.assertTrue(signals["tradable"], signals["reason"])
        self.assertIsInstance(signals["signals"], dict)

    def test_different_trends_are_not_cointegrated(self):
        # Two series growing at clearly different rates have a trending spread.
        # The gate must not call that a pair trade.
        for drift in (0.005, 0.01):
            with self.subTest(drift=drift):
                other = _random_walk(123_457, drift=drift)
                self.assertFalse(engle_granger(self.first, other)["cointegrated"])

    def test_ols_recovers_a_known_slope(self):
        alpha, beta = ols([2 * value + 5 for value in range(50)], list(range(50)))
        self.assertAlmostEqual(alpha, 5.0)
        self.assertAlmostEqual(beta, 2.0)

    def test_half_life_and_guards(self):
        self.assertIsNotNone(half_life_bars([math.exp(-0.1 * index) for index in range(80)]))
        self.assertIsNone(half_life_bars([index for index in range(80)]))
        with self.assertRaises(ValueError):
            ols([1, 2, 3], [1, 1, 1])
        with self.assertRaises(ValueError):
            adf_tstat([1, 2])
        with self.assertRaises(ValueError):
            engle_granger([1] * 40, [1] * 39)


if __name__ == "__main__":
    unittest.main()
