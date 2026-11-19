from dataclasses import replace
from itertools import islice
from math import sin
from unittest import TestCase

from model_features import BUY, HOLD, SELL, Bar
from model_portfolio import Risk
from swarm_evaluator import _Features, _replay, candidate_registry, evaluate_swarm


RULES = {"step": "0.0001", "min_base": "0.0001", "min_quote": "5"}


def bars_for_test(size):
    result = []
    previous_close = 100.0
    for i in range(size):
        close = 100 + 11 * sin(i / 4) + 6 * sin(i / 17) + i / 30
        result.append(Bar(i * 60, (i + 1) * 60, previous_close,
                          max(close, previous_close) + 1,
                          min(close, previous_close) - 1, close, 100))
        previous_close = close
    return result


class SwarmEvaluatorTests(TestCase):
    def test_default_plan_has_distinct_deterministic_parameters(self):
        registry = list(candidate_registry())
        self.assertEqual(len(registry), 100_001)
        self.assertEqual(len(set(registry)), 100_001)
        self.assertEqual(len({candidate.key for candidate in registry}), 100_001)
        self.assertEqual(len({(candidate.family, candidate.values) for candidate in registry}), 100_001)
        self.assertEqual(registry[-3:], list(islice(candidate_registry(), 99_998, None)))
        self.assertEqual({candidate.family for candidate in registry},
                         {"momentum", "mean_reversion", "breakout", "spot_grid"})

    def test_atr_grid_spaces_levels_and_applies_the_two_leg_hurdle(self):
        import numpy as np

        presets = {candidate.describe()["parameters"]["spacing"]: candidate
                   for candidate in candidate_registry(800) if candidate.family == "spot_grid"}
        self.assertEqual(presets.keys(), {"arithmetic", "geometric"})
        features = _Features(np, bars_for_test(320), 80, 320)
        for candidate in presets.values():
            self.assertIn(BUY, features.actions(candidate))
            self.assertNotIn(BUY, features.actions(candidate, grid_cost_floor=2.0))

    def test_grid_rechecks_cost_floor_at_next_executable_open(self):
        bars = [Bar(i, i + 1, price, price, price, price, 1)
                for i, price in enumerate((100, 100, 100.5, 105))]
        actions = [BUY, SELL, SELL]
        risk = Risk(fee_bps=80, slippage_bps=10)
        result = _replay(bars, actions, (1, 4), RULES, risk, 100, enforce_grid_floor=True)
        self.assertEqual(result["grid_cost_floor_rejected"], 1)
        self.assertEqual(result["round_trips"], 1)
        self.assertGreater(result["ending_eur"], 100)

    def test_final_holdout_never_changes_selection_or_validation(self):
        bars = bars_for_test(400)
        options = {"candidate_count": 240, "finalist_count": 12, "holdout_count": 3}
        result = evaluate_swarm(bars, RULES, **options)
        self.assertEqual(result["status"], "COMPLETE")
        boundary = result["splits"]["final_holdout"]["first_index"]
        changed = [replace(b, open=b.open * 3, close=b.close * 3,
                           high=b.high * 3, low=b.low * 3)
                   if i >= boundary else b for i, b in enumerate(bars)]
        after = evaluate_swarm(changed, RULES, **options)
        self.assertEqual(result["finalists"], after["finalists"])
        self.assertEqual([row["key"] for row in result["holdout"]],
                         [row["key"] for row in after["holdout"]])
        self.assertNotEqual(result["holdout"], after["holdout"])
        self.assertEqual(result["counts"]["screened"], 240)
        self.assertEqual(result["counts"]["validation_evaluated"], 12)
        self.assertEqual(result["counts"]["finalists_evaluated"], 12)
        self.assertEqual(result["counts"]["holdout_evaluated"], 3)
        self.assertFalse(result["execution_promotion"])

    def test_replay_uses_market_minimums_costs_and_each_starting_balance(self):
        bars = [Bar(i, i + 1, price, price, price, price, 1)
                for i, price in enumerate((100, 100, 120, 120))]
        actions = [BUY, SELL, HOLD]
        rules = {"step": "0.01", "min_base": "0.20", "min_quote": "20"}
        risk = Risk(fee_bps=80, slippage_bps=10)
        small = _replay(bars, actions, (1, 4), rules, risk, 25)
        large = _replay(bars, actions, (1, 4), rules, risk, 100)
        self.assertEqual((small["ending_eur"], small["fills"], small["min_size_rejected"]), (25, 0, 1))
        self.assertEqual(large["round_trips"], 1)
        self.assertEqual(large["base_quantity_bought"], 0.49)
        self.assertEqual(large["base_quantity_sold"], 0.49)
        self.assertAlmostEqual(large["fees_eur"], 0.8623216)
        self.assertAlmostEqual(large["slippage_eur"], 0.1078)
        self.assertAlmostEqual(large["ending_eur"], 108.8298784)
        self.assertAlmostEqual(large["realized_net_pnl_eur"], 8.8298784)

    def test_terminal_equity_distinguishes_open_mark_from_realized_pnl(self):
        bars = [Bar(i, i + 1, price, price, price, price, 1)
                for i, price in enumerate((100, 100, 120))]
        outcome = _replay(bars, [BUY, HOLD], (1, 3), RULES, Risk(), 100)
        self.assertTrue(outcome["open_position"])
        self.assertEqual(outcome["round_trips"], 0)
        self.assertEqual(outcome["realized_net_pnl_eur"], 0)
        self.assertGreater(outcome["unrealized_net_pnl_eur"], 0)

    def test_progress_cancellation_never_runs_validation(self):
        messages = []
        result = evaluate_swarm(bars_for_test(320), RULES, candidate_count=2_000,
                                progress=messages.append,
                                cancel=lambda: bool(messages and messages[-1]["stage"] == "screen"))
        self.assertEqual(result["status"], "CANCELLED")
        self.assertGreater(result["counts"]["screened"], 0)
        self.assertLess(result["counts"]["screened"], 2_000)
        self.assertEqual(result["counts"]["validation_evaluated"], 0)

    def test_claim_denial_keeps_validation_and_avoids_holdout_prices(self):
        class TimestampsOnly:
            def __init__(self, bar):
                self.start, self.end = bar.start, bar.end

        bars = bars_for_test(400)
        final_index = 320
        claim_calls = []

        def deny(first, last):
            claim_calls.append((first, last))
            return False

        result = evaluate_swarm(bars[:final_index] + [TimestampsOnly(b) for b in bars[final_index:]],
                                RULES, candidate_count=240, finalist_count=12, claim_holdout=deny)
        self.assertEqual(claim_calls, [(bars[final_index].start, bars[-1].end)])
        self.assertEqual(result["status"], "HOLDOUT_WITHHELD")
        self.assertGreater(len(result["holdout_selection"]), 0)
        self.assertEqual(result["holdout"], [])
        self.assertNotIn("final_holdout", result["baselines"])
        self.assertNotIn("final_holdout_stress", result["baselines"])

    def test_frozen_finalists_and_their_baselines_are_replayed_at_stressed_costs(self):
        result = evaluate_swarm(bars_for_test(400), RULES, candidate_count=240,
                                finalist_count=12, holdout_count=3, capitals=(25, 25_000))
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(result["stress_costs"]["fee_bps"], 160)
        self.assertEqual(result["stress_costs"]["slippage_bps"], 20)
        self.assertEqual([row["key"] for row in result["holdout"]], result["holdout_selection"])
        base = result["baselines"]["final_holdout"]["25000"]
        stress = result["baselines"]["final_holdout_stress"]["25000"]
        self.assertEqual(stress["cash"]["ending_eur"], base["cash"]["ending_eur"])
        self.assertLess(stress["passive"]["ending_eur"], base["passive"]["ending_eur"])
        for row in result["holdout"]:
            outcome = row["stress_results"]["25000"]
            self.assertAlmostEqual(outcome["over_passive_eur"],
                                   outcome["ending_eur"] - stress["passive"]["ending_eur"], places=7)

    def test_screen_budget_and_unavailable_book_families_are_reported(self):
        result = evaluate_swarm(bars_for_test(520), RULES, candidate_count=100,
                                finalist_count=6, holdout_count=2, max_screen_bars=80)
        self.assertEqual(result["splits"]["screen"]["bars"], 80)
        self.assertEqual(result["counts"]["requested"], 100)
        self.assertEqual(set(result["skipped_families"]),
                         {"imbalance", "spread_regime", "pair_zscore", "triangular"})
        baselines = result["baselines"]["final_holdout"]["25"]
        self.assertEqual(baselines["cash"]["ending_eur"], 25)
        self.assertEqual(baselines["passive"]["initial_eur"], 25)
        self.assertEqual(baselines["trend_20_80"]["initial_eur"], 25)
        self.assertEqual(sum(family["screened"] for family in result["families"].values()), 100)
        for family in result["families"].values():
            if family["with_screen_round_trips"]:
                self.assertGreaterEqual(family["finalists_evaluated"], 1)

    def test_insufficient_or_duplicated_chronology_is_explicit(self):
        self.assertEqual(evaluate_swarm(bars_for_test(30), RULES)["status"], "INSUFFICIENT_DATA")
        bars = bars_for_test(180)
        bars[80] = bars[79]
        with self.assertRaisesRegex(ValueError, "chronologisch"):
            evaluate_swarm(bars, RULES)

    def test_extending_the_dataset_requires_enough_unseen_bars_for_a_new_holdout(self):
        bars = bars_for_test(440)
        claims = []

        def claim(first, last):
            claims.append((first, last))
            return True

        options = {"candidate_count": 240, "finalist_count": 12, "claim_holdout": claim,
                   "holdout_not_before": bars[400].start}
        withheld = evaluate_swarm(bars[:425], RULES, **options)
        self.assertEqual(withheld["status"], "HOLDOUT_WITHHELD")
        self.assertEqual(claims, [])
        new = evaluate_swarm(bars, RULES, **options)
        self.assertEqual(new["status"], "COMPLETE")
        self.assertEqual(new["splits"]["final_holdout"]["bars"], 40)
        self.assertEqual(claims, [(bars[400].start, bars[-1].end)])
