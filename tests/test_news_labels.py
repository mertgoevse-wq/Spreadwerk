"""Real price-reaction labels for news, with a causal horizon."""
import unittest

from news_labels import HORIZON_SECONDS, reaction_label, resolve, schedule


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
        self.assertGreater(labels[0]["labeled_at"], labels[0]["available_at"])

    def test_price_before_due_cannot_close_reaction(self):
        due = 1010.0 + HORIZON_SECONDS
        rows = schedule([Story()], [Score()], {"BTC": 100.0}, now=1010.0)
        open_rows, labels = resolve(rows, {"BTC": 100.5}, now=due + 1,
                                    price_times={"BTC": due - 1})
        self.assertEqual(open_rows, rows)
        self.assertEqual(labels, [])
        open_rows, labels = resolve(rows, {"BTC": 100.5}, now=due + 2,
                                    price_times={"BTC": due + 1})
        self.assertEqual(open_rows, [])
        self.assertEqual(labels[0]["label"], "positive")

    def test_persisted_reaction_cannot_use_price_far_beyond_horizon(self):
        rows = schedule([Story()], [Score()], {"BTC": 100.0}, now=1010.0)
        self.assertEqual(resolve(rows, {"BTC": 100.5}, now=1010 + 24 * 3600), ([], []))

    def test_entry_uses_fresh_observed_price_and_starts_horizon_at_entry(self):
        self.assertEqual(schedule([Story()], [Score()], {"BTC": 100.0}, now=1011.0,
                                  price_times={"BTC": 1000.0}), [])
        rows = schedule([Story()], [Score()], {"BTC": 100.0}, now=1011.0,
                        price_times={"BTC": 1011.0})
        self.assertEqual(rows[0]["due"], 1011.0 + HORIZON_SECONDS)


if __name__ == "__main__":
    unittest.main()
