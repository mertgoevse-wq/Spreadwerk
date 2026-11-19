from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from champions import ChampionStore


def report(ending, qualified, symbol="BTCEUR"):
    return {
        "ts": "2026-11-19T18:00:00+00:00",
        "initial_eur": 25,
        "qualified": qualified,
        "cleanup": {"verified": True},
        "markets": [{
            "symbol": symbol,
            "qualified": qualified,
            "folds": [{"results": [{"case": "base", "strategy": {"ending_eur": ending}}]}],
        }],
    }


class ChampionTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = ChampionStore(Path(folder.name))

    def test_unqualified_never_becomes_champion(self):
        result = self.store.evaluate_report(report(30, False))
        self.assertEqual(result["champions"], 0)
        self.assertTrue(result["rejections"])
        self.assertIn("nicht qualifiziert", result["rejections"][0]["reason"])

    def test_challenger_must_be_better(self):
        self.store.evaluate_report(report(30, True))
        worse = self.store.evaluate_report(report(29, True))
        self.assertEqual(len(worse["promotions"]), 0)
        self.assertEqual(worse["champions"], 1)
        better = self.store.evaluate_report(report(31, True))
        self.assertEqual(len(better["promotions"]), 1)
        self.assertAlmostEqual(better["best"]["score_eur"], 31.0)

    def test_hold_only_is_not_discriminative(self):
        result = ChampionStore.discrimination({
            "status": "hold_only",
            "validation": {"unique_labels": 1, "label_counts": {"HOLD": 122}},
        })
        self.assertFalse(result["discriminative"])
        self.assertEqual(result["status"], "NOT_DISCRIMINATIVE")
        self.assertIn("HOLD", result["reason"])

    def test_two_classes_are_discriminative(self):
        result = ChampionStore.discrimination({
            "status": "shadow",
            "validation": {"unique_labels": 2, "label_counts": {"HOLD": 70, "BUY": 30}},
        })
        self.assertTrue(result["discriminative"])
        self.assertEqual(result["status"], "CANDIDATE")
