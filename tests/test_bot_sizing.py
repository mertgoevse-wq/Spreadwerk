import json
import math
import tempfile
import unittest
from pathlib import Path

from bot_sizing import compute, load_sizing

MONTHS = [f"{2010 + index // 12}-{index % 12 + 1:02d}" for index in range(120)]


def report(series):
    return {
        "data": {"markets": 56},
        "fixed_monthly": {name: [[month, value] for month, value in zip(MONTHS, values)]
                          for name, values in series.items()},
        "fixed_families": {name: {"cagr_pct": 8.0, "max_drawdown_pct": 10.0,
                                  "probability_positive": 0.99}
                           for name in series},
    }


class SizingTests(unittest.TestCase):
    def test_uncorrelated_positive_families_are_both_funded(self):
        roster = compute(report({
            "a": [0.01 + 0.02 * math.sin(index / 3) for index in range(120)],
            "b": [0.01 + 0.02 * math.cos(index / 3) for index in range(120)],
        }), budget_eur=100)
        self.assertEqual(roster["optimal_count"], 2)
        self.assertEqual({row["family"] for row in roster["selected"]}, {"a", "b"})
        self.assertAlmostEqual(sum(row["amount_eur"] for row in roster["selected"]), 80.0)
        self.assertAlmostEqual(roster["cash_eur"], 20.0)

    def test_a_copy_adds_nothing(self):
        values = [0.01 + 0.02 * math.sin(index / 3) for index in range(120)]
        roster = compute(report({"a": values, "a_copy": values}), budget_eur=100)
        self.assertEqual(roster["optimal_count"], 1)
        self.assertEqual(roster["selected"][0]["amount_eur"], 80.0)

    def test_negative_family_is_never_funded(self):
        roster = compute(report({
            "good": [0.01 + 0.02 * math.sin(index / 3) for index in range(120)],
            "bad": [-0.005] * 120,
        }), budget_eur=100)
        self.assertEqual([row["family"] for row in roster["selected"]], ["good"])

    def test_small_budget_respects_minimum_ticket(self):
        roster = compute(report({
            "a": [0.01 + 0.02 * math.sin(index / 3) for index in range(120)],
            "b": [0.01 + 0.02 * math.cos(index / 3) for index in range(120)],
        }), budget_eur=2.0)
        self.assertEqual(roster["optimal_count"], 1)
        self.assertGreaterEqual(roster["selected"][0]["amount_eur"], 1.0)

    def test_model_wiring_is_advisory_and_reports_missing_artifacts(self):
        bots = [
            {"key": "lightgbm", "label": "LightGBM", "kind": "weights", "artifact_exists": True},
            {"key": "finbert", "label": "FinBERT", "kind": "weights", "artifact_exists": False},
            {"key": "paper_live", "label": "Papier", "kind": "fixed_rules", "artifact_exists": False},
        ]
        roster = compute(report({
            "a": [0.01 + 0.02 * math.sin(index / 3) for index in range(120)],
            "b": [0.01 + 0.02 * math.cos(index / 3) for index in range(120)],
        }), bots=bots)
        wiring = roster["model_wiring"]
        self.assertEqual(wiring["mode"], "advisory_only")
        self.assertEqual({model["key"] for model in wiring["models"]}, {"lightgbm", "finbert"})
        self.assertFalse(next(model for model in wiring["models"]
                              if model["key"] == "finbert")["artifact_exists"])
        self.assertEqual(wiring["families"]["a"], ["lightgbm", "finbert"])
        self.assertEqual([row["review_models"] for row in roster["selected"]],
                         [["lightgbm", "finbert"], ["lightgbm", "finbert"]])

    def test_roster_file_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "models"
            directory.mkdir()
            (directory / "bot_roster.json").write_text(
                json.dumps({"optimal_count": 2, "selected": []}), encoding="utf-8")
            view = load_sizing(tmp)
            self.assertEqual(view["optimal_count"], 2)
            self.assertEqual(view["source"], "local_report")

    def test_roster_is_rebuilt_from_the_report_when_the_data_file_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            backtests = Path(tmp) / "backtests"
            backtests.mkdir()
            (backtests / "anchored-latest.json").write_text(
                json.dumps(report({
                    "a": [0.01 + 0.02 * math.sin(index / 3) for index in range(120)],
                    "b": [0.01 + 0.02 * math.cos(index / 3) for index in range(120)],
                })), encoding="utf-8")
            view = load_sizing(tmp)
            self.assertIsNotNone(view)
            self.assertEqual(view["source"], "recomputed_from_report")
            self.assertGreater(view["optimal_count"], 0)
            self.assertEqual({row["family"] for row in view["selected"]}, {"a", "b"})

    def test_committed_snapshot_keeps_the_card_after_a_fresh_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            view = load_sizing(tmp)
        self.assertIsNotNone(view)
        self.assertEqual(view["source"], "committed_snapshot")
        self.assertGreater(view["optimal_count"], 0)
        self.assertTrue(view.get("selected"))
        self.assertTrue(all(row.get("review_models") for row in view["selected"]))


if __name__ == "__main__":
    unittest.main()
