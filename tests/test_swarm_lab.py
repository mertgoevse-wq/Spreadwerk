from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from model_features import Bar
from swarm_lab import RECIPE, SwarmLab, _longest_contiguous


def bars_on_days(*days):
    return tuple(Bar(day * 86_400, (day + 1) * 86_400, 10, 11, 9, 10, 10, 0, 0) for day in days)


class SwarmLabTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.lab = SwarmLab(self.directory)

    def test_contiguous_windows_use_the_latest_segment_on_a_tie(self):
        self.assertEqual(_longest_contiguous(bars_on_days(10, 11, 12, 14, 16, 17)), bars_on_days(10, 11, 12))
        self.assertEqual(_longest_contiguous(bars_on_days(10, 11, 16, 17)), bars_on_days(16, 17))
        self.assertEqual(_longest_contiguous(()), ())

    def test_interrupted_run_preserves_consumed_holdout_ranges(self):
        run_id = self.lab.start()
        self.assertEqual(self.lab.claim_pending()["id"], run_id)
        self.assertTrue(self.lab._claim_holdout(run_id, "Binance:BTCEUR", 100, 200))
        reopened = SwarmLab(self.directory)
        self.assertEqual(reopened.snapshot()["status"], "QUEUED")
        self.assertFalse(reopened._claim_holdout(run_id, "Binance:BTCEUR", 150, 300))
        self.assertTrue(reopened._claim_holdout(run_id, "Binance:BTCEUR", 200, 300))
        self.assertTrue(reopened._claim_holdout(run_id, "Bitvavo:BTCEUR", 100, 200))

    def test_candidate_budget_shared_and_unchanged_evidence_reused(self):
        rules = {"step": "0.01", "min_base": "0.01", "min_quote": "5"}
        markets = [SimpleNamespace(key=f"{venue}:BTCEUR", start="2021-01-01", end="2022-01-01", rules=rules)
                   for venue in ("Binance", "Bitvavo")]
        markets.append(SimpleNamespace(key="Binance:OLDEUR", rules=None))
        discovery = SimpleNamespace(plans=markets, coverage={"Binance": {"status": "available"}})
        payload = SimpleNamespace(bars=bars_on_days(10, 11, 15), rules=rules,
                                  provenance={"data_sha256": "x", "observed_start": "2021-01-01",
                                              "observed_end": "2022-01-01"})

        def evaluate(bars, _rules, *, candidate_count, claim_holdout, **options):
            self.assertEqual(bars, bars_on_days(10, 11))
            self.assertEqual(options["capitals"], (25, 100, 1_000, 25_000))
            self.assertTrue(claim_holdout(1_000, 2_000))
            return {"status": "COMPLETE", "counts": {"screened": candidate_count,
                                                     "finalists_evaluated": 1, "holdout_evaluated": 1}}

        with (patch("mass_data.discover_plans", return_value=discovery),
              patch("mass_data.fetch_market", return_value=payload),
              patch("swarm_evaluator.evaluate_swarm", side_effect=evaluate) as evaluator):
            first = self.lab.start(candidate_budget=5)
            self.lab.run_claimed(self.lab.claim_pending(), [], lambda: False)
            initial = self.lab.snapshot(run_id=first, details=True)
            self.assertEqual(initial["status"], "COMPLETE")
            self.assertEqual(initial["totals"]["screened"], 5)
            self.assertEqual(initial["totals"]["holdout_evaluated"], 2)
            self.assertEqual([call.kwargs["candidate_count"] for call in evaluator.call_args_list], [3, 2])
            self.assertEqual(self.lab.market_report("Binance:BTCEUR")["bars_excluded_for_gaps"], 1)
            second = self.lab.start(candidate_budget=5)
            self.lab.run_claimed(self.lab.claim_pending(), [], lambda: False)
            replay = self.lab.snapshot(run_id=second, details=True)
            self.assertEqual(replay["totals"]["reused"], 2)
            self.assertEqual(replay["totals"]["screened"], 0)
            self.assertEqual(replay["totals"]["holdout_evaluated"], 0)
            self.assertEqual(self.lab.market_report("Binance:BTCEUR")["source_run"], first)
            self.assertEqual(evaluator.call_count, 2)
        self.assertEqual(list((self.directory / "swarm").iterdir()), [self.lab.path])

    def test_best_holdout_and_top_candidates_exposed_without_details(self):
        self.assertEqual(RECIPE, "spot-daily-swarm-v4")
        rules = {"step": "0.01", "min_base": "0.01", "min_quote": "5"}
        markets = [
            SimpleNamespace(key="Binance:BTCEUR", start="2021-01-01", end="2022-01-01", rules=rules),
            SimpleNamespace(key="Bitvavo:ETHEUR", start="2021-01-01", end="2022-01-01", rules=rules),
            SimpleNamespace(key="Coinbase:SOLEUR", start="2021-01-01", end="2022-01-01", rules=rules),
        ]
        discovery = SimpleNamespace(plans=markets, coverage={"Binance": {"status": "available"}})
        payload = SimpleNamespace(
            bars=bars_on_days(*range(10, 200)), rules=rules,
            provenance={"data_sha256": "y", "observed_start": "2021-01-01", "observed_end": "2022-01-01"},
        )

        holdouts = {
            3: {
                "status": "COMPLETE",
                "counts": {"screened": 3, "finalists_evaluated": 1, "holdout_evaluated": 1},
                "holdout": [{
                    "key": "atr_trend-0000001", "family": "atr_trend", "parameters": {"atr_window": 10},
                    "results": {"25": {"ending_eur": 28.4, "realized_net_pnl_eur": 3.4,
                                       "over_passive_eur": 2.1, "over_trend_eur": 1.8,
                                       "round_trips": 3, "max_drawdown_pct": 4.2}},
                    "stress_results": {"25": {"ending_eur": 27.1}},
                    "paper_evidence": {"25": True},
                }],
            },
            2: {
                "status": "COMPLETE",
                "counts": {"screened": 2, "finalists_evaluated": 1, "holdout_evaluated": 1},
                "holdout": [{
                    "key": "momentum-0000002", "family": "momentum", "parameters": {"fast_window": 5},
                    "results": {"25": {"ending_eur": 31.0, "realized_net_pnl_eur": 6.0,
                                       "over_passive_eur": -0.5, "over_trend_eur": 1.0,
                                       "round_trips": 2, "max_drawdown_pct": 5.0}},
                    "stress_results": {"25": {"ending_eur": 29.5}},
                    "paper_evidence": {"25": False},
                }],
            },
            1: {
                "status": "COMPLETE",
                "counts": {"screened": 1, "finalists_evaluated": 1, "holdout_evaluated": 1},
                "holdout": [{
                    "key": "breakout-0000003", "family": "breakout", "parameters": {"entry_window": 20},
                    "results": {"25": {"ending_eur": 26.5, "realized_net_pnl_eur": 1.5,
                                       "over_passive_eur": 0.4, "over_trend_eur": 0.2,
                                       "round_trips": 2, "max_drawdown_pct": 3.0}},
                    "stress_results": {"25": {"ending_eur": 25.8}},
                    "paper_evidence": {"25": True},
                }],
            },
        }
        calls = iter([holdouts[3], holdouts[2], holdouts[1]])
        with (patch("mass_data.discover_plans", return_value=discovery),
              patch("mass_data.fetch_market", return_value=payload),
              patch("swarm_evaluator.evaluate_swarm", side_effect=lambda *a, **kw: next(calls))):
            run_id = self.lab.start(candidate_budget=6)
            self.lab.run_claimed(self.lab.claim_pending(), [], lambda: False)

        compact = self.lab.snapshot(run_id=run_id, details=False)
        self.assertNotIn("markets", compact)
        self.assertEqual(len(compact["top_candidates"]), 3)
        # Sorted by (passed_at_25, ending_eur): passed 28.4 > passed 26.5 > non-passing 31.0
        self.assertEqual([c["market"] for c in compact["top_candidates"]],
                         ["Binance:BTCEUR", "Coinbase:SOLEUR", "Bitvavo:ETHEUR"])
        self.assertEqual(compact["top_candidates"][0]["family"], "atr_trend")
        self.assertEqual(compact["top_candidates"][0]["stress_ending_eur"], 27.1)
        self.assertTrue(compact["top_candidates"][0]["passed_at_25"])

        detailed = self.lab.snapshot(run_id=run_id, details=True)
        by_market = {m["market"]: m for m in detailed["markets"]}
        self.assertEqual(by_market["Binance:BTCEUR"]["best_holdout"]["ending_eur"], 28.4)
        self.assertEqual(by_market["Bitvavo:ETHEUR"]["best_holdout"]["passed_at_25"], False)
