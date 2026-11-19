"""Real price-reaction labels for news, with a causal horizon."""
import unittest

from news_labels import reaction_label, resolve, schedule


class Story:
    digest = "a" * 64
    text = "Bitcoin rises after ETF news"
    published = 1000.0
    symbols = ("BTC",)


class Score:
    available = 1010.0
    score = 0.8


class NewsLabelTests(unittest.TestCase):
    def test_hurdle_and_direction(self):
        self.assertEqual(reaction_label(100, 100.5)[0], "positive")
        self.assertEqual(reaction_label(100, 99.5)[0], "negative")
        self.assertEqual(reaction_label(100, 100.05)[0], "neutral")
        self.assertIsNone(reaction_label(0, 100))
        self.assertIsNone(reaction_label(float("nan"), 100))

    def test_schedule_is_causal_and_one_row_per_market(self):
        rows = schedule([Story()], [Score()], {"BTC": 100.0}, now=1010.0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["entry"], 100.0)
        self.assertEqual(rows[0]["due"], 1010.0 + 30 * 60)

    def test_only_mature_rows_are_labelled(self):
        rows = schedule([Story()], [Score()], {"BTC": 100.0}, now=1010.0)
        open_rows, labels = resolve(rows, {"BTC": 100.5}, now=1010.0 + 29 * 60)
        self.assertEqual((len(open_rows), len(labels)), (1, 0))
        open_rows, labels = resolve(rows, {"BTC": 100.5}, now=1010.0 + 30 * 60)
        self.assertEqual((len(open_rows), len(labels)), (0, 1))
        self.assertEqual(labels[0]["label"], "positive")
        self.assertEqual(labels[0]["label_source"], "price_reaction")


if __name__ == "__main__":
    unittest.main()
