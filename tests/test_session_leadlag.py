from __future__ import annotations

import unittest
from datetime import UTC, datetime
from math import sin

from model_features import Bar
from tools.session_leadlag import MIN_SAMPLES, align, evaluate

START = int(datetime(2022, 1, 3, tzinfo=UTC).timestamp())


def make_bars(closes, opens=None, *, start=START):
    out = []
    for index, close in enumerate(closes):
        open_ = close if opens is None else opens[index]
        out.append(Bar(start + index * 86_400, start + (index + 1) * 86_400,
                       open_, max(open_, close), min(open_, close), close, 1_000))
    return out


class AlignmentTests(unittest.TestCase):
    def test_uses_the_strictly_previous_predictor_bar(self):
        predictor = make_bars([100, 110, 121])
        target = make_bars([50, 50, 55], opens=[50, 50, 55])
        pairs = align(target, predictor, target="gap")
        # Target day 2 gap is 55/50-1 = 10 %; predictor day 1 return is 10 %.
        self.assertEqual(len(pairs), 1)
        self.assertAlmostEqual(pairs[-1][0], 0.10)
        self.assertAlmostEqual(pairs[-1][1], 0.10)


class EffectTests(unittest.TestCase):
    def test_strong_relation_is_detected_out_of_sample(self):
        pairs = []
        for index in range(360):
            predictor = 0.01 if index % 2 else -0.01
            target = 0.5 * predictor + 0.0002 * sin(index * 7)
            pairs.append((target, predictor))
        result = evaluate(pairs)
        self.assertIsNotNone(result)
        self.assertGreater(result["train_correlation"], 0.9)
        self.assertGreater(result["test_hit_rate"], 0.9)
        self.assertLess(result["p_value"], 0.01)

    def test_no_relation_stays_near_a_coin_flip(self):
        pairs = []
        for index in range(360):
            predictor = 0.01 if index % 2 else -0.01
            target = 0.01 if (index * 37) % 7 < 3 else -0.01
            pairs.append((target, predictor))
        result = evaluate(pairs)
        self.assertIsNotNone(result)
        self.assertLess(abs(result["train_correlation"]), 0.2)
        self.assertGreater(result["p_value"], 0.1)

    def test_too_few_samples_are_not_scored(self):
        self.assertIsNone(evaluate([(0.01, 0.01)] * (MIN_SAMPLES - 1)))


if __name__ == "__main__":
    unittest.main()
