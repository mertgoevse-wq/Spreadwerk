import json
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

    def test_only_swarm_candidates_are_blocked(self):
        walk_forward = ChampionStore.public_candidate({
            "source": "walk_forward", "qualified": True,
            "approved": True, "live_ready": True,
            "promotion_allowed": True,
        })
        self.assertTrue(walk_forward["approved"])
        self.assertTrue(walk_forward["live_ready"])
        self.assertTrue(walk_forward["promotion_allowed"])
        self.assertTrue(walk_forward["qualified"])
        self.assertEqual(walk_forward["status"], "approved")

        swarm = ChampionStore.public_candidate({
            "source": "strategy_swarm", "qualified": True,
            "approved": True, "live_ready": True,
            "promotion_allowed": True,
        })
        self.assertTrue(swarm["holdout_passed"])
        self.assertFalse(swarm["qualified"])
        self.assertFalse(swarm["approved"])
        self.assertFalse(swarm["live_ready"])
        self.assertFalse(swarm["promotion_allowed"])
        self.assertEqual(swarm["status"], "not_approved")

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

    def test_evaluate_swarm_run_records_nonapproved_candidate_and_rejections(self):
        swarm_snapshot = {
            "id": "run123",
            "status": "COMPLETE",
            "observed_until": "2026-11-18",
            "markets": [
                {
                    "market": "Binance:BTCEUR",
                    "data_until": "2026-11-18",
                    "best_holdout": {
                        "family": "atr_trend",
                        "parameters": {"trend_window": 40},
                        "ending_eur": 29.5,
                        "realized_net_pnl_eur": 4.5,
                        "stress_ending_eur": 27.2,
                        "over_passive_eur": 2.1,
                        "over_trend_eur": 1.4,
                        "round_trips": 4,
                        "max_drawdown_pct": 5.1,
                        "passed_at_25": True,
                    },
                },
                {
                    # Passes base 25 EUR but fails double stress cost check.
                    "market": "Bitvavo:ETHEUR",
                    "data_until": "2026-11-18",
                    "best_holdout": {
                        "family": "spot_grid",
                        "parameters": {"anchor_window": 20},
                        "ending_eur": 26.2,
                        "realized_net_pnl_eur": 1.2,
                        "stress_ending_eur": 24.9,
                        "over_passive_eur": 0.8,
                        "over_trend_eur": 0.4,
                        "round_trips": 6,
                        "max_drawdown_pct": 6.5,
                        "passed_at_25": True,
                    },
                },
                {
                    # High ending value but failed passed_at_25 gate.
                    "market": "Coinbase:SOLEUR",
                    "data_until": "2026-11-18",
                    "best_holdout": {
                        "family": "breakout",
                        "parameters": {"entry_window": 20},
                        "ending_eur": 31.0,
                        "realized_net_pnl_eur": 6.0,
                        "stress_ending_eur": 29.0,
                        "over_passive_eur": -1.2,
                        "over_trend_eur": 2.0,
                        "round_trips": 2,
                        "max_drawdown_pct": 8.0,
                        "passed_at_25": False,
                    },
                },
            ],
        }
        result = self.store.evaluate_swarm_run(swarm_snapshot)
        self.assertEqual(result["champions"], 0)
        self.assertEqual(result["promotions"], [])
        self.assertEqual(result["candidates_count"], 1)
        self.assertEqual(result["candidates"][0]["symbol"], "BTCEUR")
        self.assertEqual(result["best"]["symbol"], "BTCEUR")
        self.assertFalse(result["best"]["qualified"])
        self.assertFalse(result["best"]["approved"])
        self.assertFalse(result["best"]["promotion_allowed"])
        self.assertTrue(result["best"]["holdout_passed"])
        self.assertEqual(result["best"]["status"], "not_approved")
        self.assertEqual(len(result["rejections"]), 2)
        reasons = {row["symbol"]: row["reason"] for row in result["rejections"]}
        self.assertIn("Stress-Test", reasons["ETHEUR"])
        self.assertIn("nicht bei 25", reasons["SOLEUR"])
        summary = self.store.summary()
        self.assertIn("BTCEUR", summary["markets"])
        self.assertEqual(summary["champions"], 0)
        self.assertEqual(summary["candidates"], 1)
        self.assertEqual(summary["markets"]["BTCEUR"]["source"], "strategy_swarm")
        self.assertFalse(summary["best"]["approved"])
        self.assertFalse(summary["last_candidates"][0]["approved"])

    def test_legacy_swarm_qualified_flag_is_exposed_as_not_approved(self):
        self.store.path.write_text(json.dumps({
            "version": 1,
            "markets": {
                "BREVEUR": {
                    "symbol": "BREVEUR", "score_eur": 35.65, "source": "strategy_swarm",
                    "qualified": True, "passed_at_25": True,
                },
            },
            "promotions": [],
        }), encoding="utf-8")
        summary = self.store.summary()
        self.assertEqual(summary["champions"], 0)
        self.assertEqual(summary["candidates"], 1)
        self.assertFalse(summary["best"]["qualified"])
        self.assertFalse(summary["best"]["promotion_allowed"])
        self.assertTrue(summary["best"]["holdout_passed"])
        self.assertEqual(summary["best"]["status"], "not_approved")

    def test_evaluate_swarm_run_supports_top_candidates_and_skips_incomplete_runs(self):
        incomplete = self.store.evaluate_swarm_run({"status": "CANCELLED", "top_candidates": []})
        self.assertEqual(incomplete["champions"], 0)
        res = self.store.evaluate_swarm_run({
            "status": "PARTIAL",
            "top_candidates": [{
                "market": "Kraken:XRPEUR",
                "family": "atr_trend",
                "parameters": {"atr_window": 14},
                "ending_eur": 27.8,
                "realized_net_pnl_eur": 2.8,
                "stress_ending_eur": 26.1,
                "passed_at_25": True,
            }],
        })
        self.assertEqual(res["champions"], 0)
        self.assertEqual(res["candidates_count"], 1)
        self.assertEqual(res["best"]["symbol"], "XRPEUR")
        self.assertFalse(res["best"]["approved"])
