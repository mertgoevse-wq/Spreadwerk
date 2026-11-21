import unittest

import probability


class ProbabilityTests(unittest.TestCase):
    def test_brier_and_log_loss_rank_a_good_forecast_better(self):
        good = [(0.9, 1.0)] * 10 + [(0.1, 0.0)] * 10
        bad = [(0.5, 1.0)] * 10 + [(0.5, 0.0)] * 10
        self.assertLess(probability.brier_score(good), probability.brier_score(bad))
        self.assertLess(probability.log_loss(good), probability.log_loss(bad))
        self.assertEqual(probability.brier_score([]), None)

    def test_reliability_and_calibration_error_are_reported(self):
        rows = [(0.9, 1.0)] * 5 + [(0.2, 0.0)] * 5
        parts = probability.reliability(rows, bins=5)
        self.assertEqual(sum(part["count"] for part in parts), 10)
        self.assertLess(probability.expected_calibration_error(rows), 0.2)

    def test_temperature_softens_overconfident_probabilities(self):
        rows = [(0.99, 1.0)] * 6 + [(0.99, 0.0)] * 14
        fit = probability.fit_temperature(rows)
        self.assertGreater(fit["temperature"], 1.0)
        self.assertLess(probability.apply_temperature(0.99, fit["temperature"]), 0.99)

    def test_bootstrap_needs_samples_and_detects_positive_drift(self):
        self.assertIsNone(probability.block_bootstrap_probability([0.01] * 5))
        positive = probability.block_bootstrap_probability([0.002] * 120)
        self.assertGreater(positive, 0.95)
        negative = probability.block_bootstrap_probability([-0.002] * 120)
        self.assertLess(negative, 0.05)

    def test_paired_edge_requires_equal_lengths(self):
        self.assertIsNone(probability.paired_edge_probability([0.01] * 30, [0.0] * 29))
        edge = probability.paired_edge_probability([0.01] * 60, [0.0] * 60)
        self.assertGreater(edge, 0.95)

    def test_benjamini_hochberg_rejects_only_surviving_tests(self):
        result = probability.benjamini_hochberg([0.001, 0.002, 0.04, 0.6], alpha=0.10)
        self.assertEqual(result["tests"], 4)
        self.assertIn(0, result["rejected"])
        self.assertNotIn(3, result["rejected"])
        self.assertGreater(result["q_values"][3], 0.10)
        many = probability.benjamini_hochberg([0.02] * 56, alpha=0.01)
        self.assertEqual(many["rejected"], [])

    def test_kelly_is_capped_and_never_bets_without_edge(self):
        self.assertEqual(probability.kelly_fraction(0.4, 1.0), 0.0)
        self.assertEqual(probability.kelly_fraction(0.9, 1.0, cap=0.1), 0.1)
        self.assertAlmostEqual(probability.expected_value(0.6, 2.0, 1.0), 0.8)

    def test_invalid_pairs_are_rejected(self):
        with self.assertRaises(ValueError):
            probability.brier_score([(1.4, 1.0)])
        with self.assertRaises(ValueError):
            probability.expected_value(1.2, 1.0, 1.0)


if __name__ == "__main__":
    unittest.main()
