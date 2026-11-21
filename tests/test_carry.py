from __future__ import annotations

import unittest
from datetime import UTC, datetime

from carry import (annualized_roll, carry_state, curve_roll, curve_signal,
                   evaluate_signal, strategy_series, vix_states)
from model_features import Bar

START = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp())


def bars(count=400, drift=0.001):
    out, price = [], 100.0
    for index in range(count):
        close = price * (1 + drift)
        out.append(Bar(START + index * 86_400, START + (index + 1) * 86_400,
                       price, max(price, close), min(price, close), close, 1_000))
        price = close
    return out


def iso(index):
    return datetime.fromtimestamp(START + index * 86_400, UTC).date().isoformat()


class RollTests(unittest.TestCase):
    def test_backwardation_produces_a_positive_long_roll(self):
        self.assertGreater(annualized_roll(110, 100, 1), 0)

    def test_contango_produces_a_negative_long_roll(self):
        self.assertLess(annualized_roll(100, 110, 1), 0)

    def test_flat_curve_is_flat(self):
        self.assertAlmostEqual(annualized_roll(100, 100, 3), 0.0)

    def test_curve_uses_the_front_two_points(self):
        roll = curve_roll([(3, 95), (1, 105), (6, 90)])
        self.assertGreater(roll, 0)
        self.assertEqual(curve_roll([(1, 105), (3, 95)]),
                         annualized_roll(105, 95, 2))

    def test_a_short_curve_is_rejected(self):
        with self.assertRaises(ValueError):
            curve_roll([(1, 100)])
        with self.assertRaises(ValueError):
            annualized_roll(0, 100, 1)

    def test_state_names_the_numeric_direction(self):
        self.assertEqual(carry_state(0.05), "backwardation")
        self.assertEqual(carry_state(-0.05), "contango")
        self.assertEqual(carry_state(0.0), "flat")


class CurveSignalTests(unittest.TestCase):
    def test_signal_uses_only_the_requested_day(self):
        curves = {"2024-01-02": {"CL": [(1, 110), (2, 100)]},
                  "2024-01-03": {"CL": [(1, 90), (2, 100)]}}
        first = curve_signal(curves, "2024-01-02")
        second = curve_signal(curves, "2024-01-03")
        self.assertEqual(first["CL"]["state"], "backwardation")
        self.assertEqual(second["CL"]["state"], "contango")
        self.assertIsNone(curve_signal(curves, "2024-01-04"))

    def test_invalid_points_are_skipped(self):
        curves = {"2024-01-02": {"CL": [(1, 0), (2, 100)], "GC": [(1, 110), (2, 100)]}}
        result = curve_signal(curves, "2024-01-02")
        self.assertNotIn("CL", result)
        self.assertIn("GC", result)


class EvaluationTests(unittest.TestCase):
    def test_signal_is_shifted_by_one_day_and_charged(self):
        price = bars(400, drift=0.001)
        states = {iso(index): {"state": "backwardation" if index < 250 else "contango"}
                  for index in range(400)}
        result = evaluate_signal(price, states, costs_bps=10, rebalance=1)
        self.assertIsNotNone(result)
        self.assertEqual(result["samples"], 399)
        self.assertLess(result["average_exposure"], 1.0)
        self.assertIn("holdout", result)
        self.assertLess(result["holdout"]["strategy"]["total_pct"],
                        result["selection"]["strategy"]["total_pct"])

    def test_too_short_a_sample_returns_none(self):
        price = bars(120)
        states = {iso(index): {"state": "backwardation"} for index in range(120)}
        self.assertIsNone(evaluate_signal(price, states))

    def test_future_states_do_not_change_earlier_returns(self):
        price = bars(400)
        states = {iso(index): {"state": "backwardation"} for index in range(400)}
        altered = dict(states)
        for index in range(300, 400):
            altered[iso(index)] = {"state": "contango"}
        full = strategy_series(price, states)[0]
        changed = strategy_series(price, altered)[0]
        self.assertEqual(full[:299], changed[:299])
        self.assertNotEqual(full[305:], changed[305:])

    def test_exposure_is_reported_from_actual_holding(self):
        price = bars(400)
        states = {iso(index): {"state": "contango"} for index in range(400)}
        result = evaluate_signal(price, states, rebalance=1)
        self.assertEqual(result["average_exposure"], 0.0)

    def test_vix_states_use_the_short_and_three_month_close(self):
        short, long = bars(300, drift=0.0), bars(300, drift=0.0)
        short = [Bar(bar.start, bar.end, 20, 20, 20, 20, 0) for bar in short]
        long = [Bar(bar.start, bar.end, 22, 22, 22, 22, 0) for bar in long]
        states = vix_states(short, long)
        self.assertEqual(states[iso(0)]["state"], "contango")
        self.assertGreater(states[iso(0)]["ratio_3m"], 1)


if __name__ == "__main__":
    unittest.main()
