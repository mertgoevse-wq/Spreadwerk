from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta

from model_features import BUY, Bar
from news_gate import (gate_signals, market_keywords, matched, sentiment_before,
                       tone)

START = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp())


def bars(count=400):
    return [Bar(START + index * 86_400, START + (index + 1) * 86_400,
                100 + index * 0.01, 101 + index * 0.01, 99 + index * 0.01,
                100 + index * 0.01, 1_000) for index in range(count)]


class ToneTests(unittest.TestCase):
    def test_positive_negative_and_neutral(self):
        self.assertGreater(tone("NVIDIA beats estimates with record growth"), 0)
        self.assertLess(tone("Company misses guidance and cuts jobs"), 0)
        self.assertEqual(tone("The company published a statement"), 0.0)


class KeywordTests(unittest.TestCase):
    def test_keywords_include_symbol_name_and_category(self):
        keywords = market_keywords("NVDA", "NVIDIA", "Aktien USA")
        self.assertIn("nvda", keywords)
        self.assertIn("nvidia", keywords)

    def test_commodity_category_adds_sector_words(self):
        keywords = market_keywords("GC=F", "Gold", "Rohstoffe")
        self.assertIn("gold", keywords)
        self.assertIn("commodity", keywords)

    def test_matching_is_case_insensitive(self):
        articles = [{"title": "NVIDIA and Apple rally", "seen": datetime.now(UTC)}]
        self.assertEqual(len(matched(articles, {"nvidia"})), 1)
        self.assertEqual(len(matched(articles, {"tesla"})), 0)


class WindowTests(unittest.TestCase):
    def test_only_articles_strictly_before_the_decision_are_used(self):
        moment = datetime(2020, 1, 10, 12, tzinfo=UTC)
        articles = [
            {"title": "NVIDIA beats estimates", "seen": moment - timedelta(hours=2)},
            {"title": "NVIDIA beats estimates", "seen": moment + timedelta(hours=1)},
        ]
        score, count = sentiment_before(articles, int(moment.timestamp()), window_days=3)
        self.assertEqual(count, 1)
        self.assertGreater(score, 0)

    def test_articles_outside_the_window_are_ignored(self):
        moment = datetime(2020, 1, 10, 12, tzinfo=UTC)
        articles = [{"title": "NVIDIA cuts guidance",
                     "seen": moment - timedelta(days=10)}]
        score, count = sentiment_before(articles, int(moment.timestamp()), window_days=3)
        self.assertEqual((score, count), (0.0, 0))


class GateTests(unittest.TestCase):
    def test_negative_news_blocks_a_buy(self):
        source = bars()
        stamp = int(datetime(2020, 1, 10, tzinfo=UTC).timestamp())
        index = next(i for i, bar in enumerate(source) if bar.start >= stamp)
        signals = {index: BUY}
        articles = [{"title": "NVIDIA misses and cuts guidance",
                     "seen": datetime(2020, 1, 9, 23, tzinfo=UTC)}]
        gated, blocked = gate_signals(source, signals, articles, threshold=-0.5)
        self.assertEqual(blocked, 1)
        self.assertEqual(gated, {})

    def test_neutral_or_foreign_news_does_not_block(self):
        source = bars()
        stamp = int(datetime(2020, 1, 10, tzinfo=UTC).timestamp())
        index = next(i for i, bar in enumerate(source) if bar.start >= stamp)
        articles = [{"title": "Unrelated market commentary",
                     "seen": datetime(2020, 1, 9, tzinfo=UTC)}]
        gated, blocked = gate_signals(source, {index: BUY}, articles)
        self.assertEqual(blocked, 0)
        self.assertIn(index, gated)


if __name__ == "__main__":
    unittest.main()
