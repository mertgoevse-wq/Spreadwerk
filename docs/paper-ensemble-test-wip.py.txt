import unittest
from datetime import datetime, timedelta, timezone

from paper_ensemble import (
    Action,
    BenchmarkSample,
    BenchmarkStatus,
    DecisionReason,
    Direction,
    EnsembleConfig,
    Model,
    ModelSignal,
    benchmark,
    decide,
)


def signal(model, direction, confidence=0.9):
    return ModelSignal(model, direction, confidence if direction in ('up', 'down') else None)


def sample(day, forward_return, *directions, risk_allowed=True):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc) + timedelta(days=day)
    return BenchmarkSample(
        start, start + timedelta(days=1),
        tuple(signal(model, direction) for model, direction in zip(Model, directions)),
        forward_return, risk_allowed,
    )


class DecisionTests(unittest.TestCase):
    def test_risk_vetoes_unanimous_up(self):
        result = decide([signal(model, 'up') for model in Model], risk_allowed=False)
        self.assertEqual((result.action, result.reason), (Action.CASH, DecisionReason.RISK_BLOCKED))

    def test_technical_agreement_is_order_independent_and_sentiment_cannot_change_it(self):
        technical = [signal('lightgbm', 'up', 0.6), signal('lstm', 'up'), signal('ppo', 'down', 0.59)]
        for direction in Direction:
            with self.subTest(direction=direction):
                sentiment = signal('finbert', direction)
                signals = [*technical, sentiment]
                result = decide(signals, risk_allowed=True)
                self.assertEqual(result, decide(reversed(signals), risk_allowed=True))
                self.assertEqual((result.action, result.reason), (Action.LONG, DecisionReason.UP_CONSENSUS))
                self.assertEqual(result.finbert, sentiment)

    def test_confident_minorities_force_cash(self):
        signals = sample(0, 0, 'up', 'up', 'down', 'up').signals
        result = decide(signals, risk_allowed=True)
        self.assertEqual((result.action, result.reason), (Action.CASH, DecisionReason.TECHNICAL_CONFLICT))

    def test_sentiment_cannot_create_consensus_and_missing_is_not_abstention(self):
        signals = [signal('lightgbm', 'up'), signal('lstm', 'abstain'), signal('finbert', 'up')]
        result = decide(signals, risk_allowed=True)
        self.assertEqual((result.action, result.reason), (Action.CASH, DecisionReason.INSUFFICIENT_CONSENSUS))
        self.assertEqual(result.signals[1].direction, Direction.ABSTAIN)
        self.assertEqual(result.signals[2].direction, Direction.UNAVAILABLE)
        self.assertIsNone(result.signals[2].confidence)

    def test_down_consensus_means_cash_not_short(self):
        signals = sample(0, 0, 'down', 'down', 'unavailable', 'up').signals
        result = decide(signals, risk_allowed=True)
        self.assertEqual((result.action, result.reason), (Action.CASH, DecisionReason.DOWN_CONSENSUS))

    def test_malformed_inputs_fail_explicitly(self):
        for model, direction, confidence in (
            ('other', 'up', 0.9), ('ppo', 'buy', 0.9), ('ppo', 'up', None),
            ('ppo', 'up', float('nan')), ('ppo', 'up', 1.01), ('ppo', 'up', True),
            ('ppo', 'unavailable', 0), ('ppo', 'abstain', 0),
        ):
            with self.subTest(model=model, direction=direction, confidence=confidence):
                with self.assertRaises(ValueError):
                    ModelSignal(model, direction, confidence)
        with self.assertRaises(ValueError):
            decide([signal('ppo', 'up'), signal('ppo', 'down')], risk_allowed=True)
        with self.assertRaises(ValueError):
            decide([], risk_allowed='false')
        with self.assertRaises(ValueError):
            EnsembleConfig(min_agreeing_models=1)
        with self.assertRaises(ValueError):
            EnsembleConfig(min_trades=True)


class BenchmarkTests(unittest.TestCase):
    def test_policies_share_calendar_risk_gate_and_roundtrip_cost(self):
        rows = [
            sample(0, 0.06, 'up', 'up', 'abstain', 'down'),
            sample(1, -0.04, 'up', 'down', 'down', 'up'),
            sample(2, -0.03, 'down', 'up', 'down', 'up'),
            sample(3, -0.02, 'down', 'down', 'up', 'up'),
            sample(4, 0.20, 'up', 'up', 'up', 'up', risk_allowed=False),
        ]
        config = EnsembleConfig(min_samples=5, min_trades=1, min_model_observations=1)
        result = benchmark(iter(rows), roundtrip_cost_bps=100, config=config)
        self.assertEqual(result.status, BenchmarkStatus.BEATS_BASELINES)
        self.assertFalse(result.promotion_allowed)
        self.assertEqual(result.evidence_gaps, ())
        expectations = [
            (result.ensemble, 1, 2, 0.05), (result.cash, 0, 5, 0),
            (result.per_model[Model.LIGHTGBM], 2, 4, 0),
            (result.per_model[Model.LSTM], 2, 4, 0.01),
            (result.per_model[Model.PPO], 1, 3, -0.03),
            (result.per_model[Model.FINBERT], 3, 4, -0.12),
        ]
        for performance, trades, usable, net in expectations:
            self.assertEqual((performance.sample_count, performance.trade_count), (5, trades))
            self.assertEqual(performance.usable_observations, usable)
            self.assertAlmostEqual(performance.net_return_sum, net)

    def test_insufficient_model_coverage_and_trade_counts_keep_evidence_inconclusive(self):
        config = EnsembleConfig(min_samples=2, min_trades=2, min_model_observations=1)
        result = benchmark([sample(0, 0.50, 'up', 'up')], roundtrip_cost_bps=0, config=config)
        self.assertEqual(result.status, BenchmarkStatus.INSUFFICIENT_EVIDENCE)
        self.assertEqual(len(result.evidence_gaps), 4)
        self.assertEqual(result.per_model[Model.FINBERT].sample_count, 1)
        self.assertEqual(result.per_model[Model.FINBERT].usable_observations, 0)
        self.assertFalse(result.promotion_allowed)
        self.assertEqual(benchmark([], roundtrip_cost_bps=0).cash.sample_count, 0)

    def test_cannot_beat_cash_after_cost_or_claim_a_tie_as_a_win(self):
        config = EnsembleConfig(min_samples=1, min_trades=1, min_model_observations=1)
        row = sample(0, 0.005, 'up', 'up', 'up', 'down')
        for cost in (0, 100):
            with self.subTest(cost=cost):
                result = benchmark([row], roundtrip_cost_bps=cost, config=config)
                self.assertAlmostEqual(result.ensemble.net_return_sum, 0.005 - cost / 10_000)
                self.assertEqual(result.status, BenchmarkStatus.NOT_BETTER_THAN_BASELINES)
                self.assertFalse(result.promotion_allowed)

    def test_chronology_rejects_duplicate_reversed_or_overlapping_windows(self):
        first, second = sample(0, 0), sample(1, 0)
        overlap = BenchmarkSample(
            first.decision_at + timedelta(hours=1), second.outcome_at, (), 0, True,
        )
        for rows in ([first, first], [second, first], [first, overlap]):
            with self.subTest(rows=rows):
                with self.assertRaises(ValueError):
                    benchmark(rows, roundtrip_cost_bps=0)
        self.assertEqual(benchmark([first, second], roundtrip_cost_bps=0).cash.sample_count, 2)

    def test_sample_and_cost_validation(self):
        row = sample(0, 0)
        for start, end, forward_return in (
            (row.decision_at.replace(tzinfo=None), row.outcome_at, 0),
            (row.decision_at, row.decision_at, 0),
            (row.decision_at, row.outcome_at, -1.01),
            (row.decision_at, row.outcome_at, float('inf')),
        ):
            with self.assertRaises(ValueError):
                BenchmarkSample(start, end, (), forward_return, True)
        for cost in (-1, True, float('nan'), float('inf'), '10'):
            with self.subTest(cost=cost):
                with self.assertRaises(ValueError):
                    benchmark([row], roundtrip_cost_bps=cost)


if __name__ == '__main__':
    unittest.main()
