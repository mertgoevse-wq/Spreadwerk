from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from model_features import Bar
from swarm_lab import SwarmLab, _longest_contiguous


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
