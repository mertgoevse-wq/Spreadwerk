from __future__ import annotations

import unittest

from deflated_sharpe import deflated_sharpe, expected_max_sharpe, sharpe_ratio


def returns(count=120, mean=0.001):
    return [mean + (0.01 if index % 2 else -0.009) for index in range(count)]


class DeflatedSharpeTests(unittest.TestCase):
    def test_more_trials_lower_the_deflated_probability(self):
        sample = returns()
        one = deflated_sharpe(sample, 1)
        many = deflated_sharpe(sample, 500)
        self.assertEqual(one["status"], "ok")
        self.assertGreater(one["deflated_probability"], many["deflated_probability"])

    def test_expected_max_rises_with_trials(self):
        low = expected_max_sharpe(5, sharpe_std=0.1)
        high = expected_max_sharpe(500, sharpe_std=0.1)
        self.assertGreater(high, low)

    def test_too_few_observations_is_named(self):
        self.assertEqual(deflated_sharpe([0.01] * 5, 10)["status"],
                         "insufficient_evidence")

    def test_flat_series_has_no_sharpe(self):
        self.assertIsNone(sharpe_ratio([0.0] * 100))


if __name__ == "__main__":
    unittest.main()
