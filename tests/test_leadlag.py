from __future__ import annotations

import unittest
from datetime import UTC, datetime

from leadlag import pairs_at_lag, tradable_rule
from model_features import Bar

START = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp())


def predictor_bars(count=600):
    out, price = [], 100.0
    for index in range(count):
        change = 0.002 + 0.005 * (((index * 37 + 11) % 19) - 9) / 9
        close = price * (1 + change)
        out.append(Bar(START + index * 86_400, START + (index + 1) * 86_400,
                       price, max(price, close), min(price, close), close, 1_000))
        price = close
    return out


def target_bars(predictor, beta=0.6):
    out = []
    for index in range(len(predictor)):
        previous = predictor[index - 1].close / predictor[index - 2].close - 1 if index >= 2 else 0.0
        intraday = beta * previous
        open_ = 100.0 * (1 + 0.0001 * (index % 5))
        close = open_ * (1 + intraday)
        out.append(Bar(START + index * 86_400, START + (index + 1) * 86_400,
                       open_, max(open_, close), min(open_, close), close, 1_000))
    return out


class LagTests(unittest.TestCase):
    def test_lag_zero_uses_the_immediately_previous_session(self):
        predictor = predictor_bars()
        target = target_bars(predictor)
        pairs = pairs_at_lag(target, predictor, lag=0, target="intraday")
        self.assertGreater(len(pairs), 500)
        self.assertTrue(all(isinstance(row[0], float) and isinstance(row[1], float)
                            for row in pairs))

    def test_a_lag_one_pair_uses_an_older_predictor(self):
        predictor = predictor_bars()
        target = target_bars(predictor)
        zero = pairs_at_lag(target, predictor, lag=0)
        one = pairs_at_lag(target, predictor, lag=1)
        # One extra session is needed before the first pair can be formed, so
        # the lists are offset by one target day.  Compare the same target day.
        self.assertEqual(len(zero), len(one) + 1)
        self.assertTrue(any(zero[index][1] != one[index - 1][1]
                            for index in range(1, len(one))))


class RuleTests(unittest.TestCase):
    def test_the_fitted_rule_finds_the_planted_lead(self):
        predictor = predictor_bars()
        target = target_bars(predictor)
        result = tradable_rule(pairs_at_lag(target, predictor, lag=0), cost_bps=10)
        self.assertIsNotNone(result)
        self.assertGreater(result["beta"], 0.4)
        self.assertGreater(result["test_correlation"], 0.5)
        self.assertGreater(result["hit_rate"], 0.9)
        self.assertGreater(result["mean_gross_bps"], 0)
        self.assertTrue(result["covers_cost"])

    def test_a_two_day_old_predictor_is_weaker(self):
        predictor = predictor_bars()
        target = target_bars(predictor)
        fresh = tradable_rule(pairs_at_lag(target, predictor, lag=0), cost_bps=0)
        stale = tradable_rule(pairs_at_lag(target, predictor, lag=1), cost_bps=0)
        self.assertGreater(fresh["test_correlation"], stale["test_correlation"])

    def test_too_few_pairs_return_none(self):
        self.assertIsNone(tradable_rule([(0.0, 0.0)] * 20))


if __name__ == "__main__":
    unittest.main()
