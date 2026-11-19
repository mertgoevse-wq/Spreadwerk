import unittest
from dataclasses import replace
from unittest.mock import patch

from model_features import BUY, HOLD, LABELS, Bar, Sentiment, SentimentCursor, causal_examples
from model_live import LiveFeatures
from model_portfolio import Portfolio, Risk
from providers import ProviderConfig, chat_completion, fetch_models
from strategy_lab import fixed_trend, folds


RULES = {"step": "0.001", "min_base": "0.001", "min_quote": "5"}


def series(length):
    return [Bar(i + 1, i + 2, 100 + i, 101 + i, 99 + i, 100 + i, 1_000 + i)
            for i in range(length)]


class ModelLabTests(unittest.TestCase):
    def test_future_orderbook_and_news_do_not_rewrite_prior_features(self):
        bars = series(100)
        original = list(causal_examples(bars, 4, 40))
        changed = list(causal_examples(
            bars[:50] + [replace(item, imbalance=0.99, spread_bps=999) for item in bars[50:]],
            4, 40, [Sentiment(55, 0.8, 0.9)]))
        self.assertEqual(repr(original[:23]), repr(changed[:23]))
        self.assertEqual(changed[34][1][10], 0.8 * 0.9 * 2 ** (-(61 - 55) / 3600)
                         / (2 ** (-(61 - 55) / 3600)))

    def test_baseline_and_temporal_folds_end_without_future_overlap(self):
        windows = list(folds(350))
        self.assertEqual(windows[0][0], 175)
        self.assertEqual(windows[-1][1], 350)
        bars = series(100)
        self.assertEqual(fixed_trend(bars, 95, 95)[95], BUY)
        self.assertEqual(fixed_trend(bars[:95] + [replace(bars[95], close=194)], 95, 95)[95], BUY)

    def test_fees_position_cap_and_drawdown_lock(self):
        account = Portfolio(RULES, Risk())
        self.assertEqual(account.execute(BUY, 100), BUY)
        self.assertGreaterEqual(float(account.cash), 12.5)
        account.observe(50)
        self.assertTrue(account.locked)
        self.assertEqual(LABELS[account.execute(HOLD, 49)], "SELL")
        self.assertEqual(account.execute(BUY, 50), HOLD)
        self.assertEqual(account.summary(50)["round_trips"], 1)

    def test_live_gaps_cannot_produce_a_matured_label(self):
        live = LiveFeatures()
        inputs = {"bid": 100, "ask": 101, "bid_size": 2, "ask_size": 3}
        for second in range(100, 135):
            live.observe({**inputs, "second": second, "source_ts": second})
        self.assertFalse(live.examples)
        live.observe({**inputs, "second": 136, "source_ts": 136})
        self.assertFalse(live.examples)
        for second in range(137, 181):
            live.observe({**inputs, "second": second, "source_ts": second})
        self.assertGreater(live.labeled, 0)

    def test_sentiment_decay_has_no_future_news(self):
        cursor = SentimentCursor([Sentiment(10, -1.0, 0.8), Sentiment(3_610, 1.0, 0.8)])
        self.assertEqual(cursor.at(10), (-0.8, 0.8))
        self.assertAlmostEqual(cursor.at(3_610)[0], 0.8 / 3)

    @patch("providers._request_json")
    def test_anthropic_messages_and_model_pagination(self, request):
        request.return_value = {"content": [{"type": "text", "text": "HOLD"}]}
        config = ProviderConfig("https://api.anthropic.com/v1", "demo", api_key="placeholder", protocol="anthropic")
        self.assertEqual(chat_completion(config, [{"role": "system", "content": "Rules"},
                                                   {"role": "user", "content": "State"}]), "HOLD")
        args, kwargs = request.call_args
        self.assertEqual(args[1], "/messages")
        self.assertEqual(kwargs["protocol"], "anthropic")
        self.assertIn(b'"system": "Rules"', kwargs["payload"])
        request.side_effect = [{"data": [{"id": "a"}], "last_id": "a", "has_more": True},
                               {"data": [{"id": "b"}], "has_more": False}]
        self.assertEqual(fetch_models(config.base_url, protocol="anthropic"), [{"id": "a"}, {"id": "b"}])
