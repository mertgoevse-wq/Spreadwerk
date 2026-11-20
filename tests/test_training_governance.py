import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

import training_governance as gov


class GovernanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "models").mkdir()

    def test_reference_is_frozen_once_and_never_overwritten(self):
        (self.root / "models" / "crypto_daily.json").write_text('{"data_until": "2026-11-19"}',
                                                               encoding="utf-8")
        first = gov.freeze_reference(self.root)
        self.assertTrue(first["frozen"])
        second = gov.freeze_reference(self.root)
        self.assertFalse(second["frozen"])
        stored = json.loads((self.root / "models" / "reference.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["data"]["bars_until"], "2026-11-19")

    def test_candidate_needs_measured_net_and_risk(self):
        reference = {"net_eur": 2.0, "max_drawdown_pct": 5.0, "trades": 10}
        missing = gov.compare_candidate(reference, {"net_eur": None, "max_drawdown_pct": 3.0, "trades": 10})
        self.assertEqual(missing["decision"], "inconclusive")
        no_trades = gov.compare_candidate(reference, {"net_eur": 9.0, "max_drawdown_pct": 2.0, "trades": 0})
        self.assertEqual(no_trades["decision"], "inconclusive")

    def test_higher_drawdown_keeps_reference_and_never_auto_promotes(self):
        reference = {"net_eur": 1.0, "max_drawdown_pct": 4.0, "trades": 8}
        risky = gov.compare_candidate(reference, {"net_eur": 9.0, "max_drawdown_pct": 6.0, "trades": 8})
        self.assertEqual(risky["decision"], "keep_reference")
        self.assertFalse(risky["auto_promote"])
        better = gov.compare_candidate(reference, {"net_eur": 3.0, "max_drawdown_pct": 4.0, "trades": 8})
        self.assertEqual(better["decision"], "candidate_better")
        self.assertFalse(better["auto_promote"])
        small = gov.compare_candidate(reference, {"net_eur": 1.4, "max_drawdown_pct": 4.0, "trades": 8})
        self.assertEqual(small["decision"], "keep_reference")

    def test_nightly_runs_after_new_data_but_not_within_the_interval(self):
        (self.root / "models" / "crypto_daily.json").write_text('{"data_until": "2026-11-01"}',
                                                               encoding="utf-8")
        self.assertTrue(gov.nightly_due(self.root)["due"])
        gov.freeze_reference(self.root)
        due = gov.nightly_due(self.root)
        self.assertFalse(due["due"])
        (self.root / "models" / "crypto_daily.json").write_text('{"data_until": "2026-11-20"}',
                                                               encoding="utf-8")
        self.assertTrue(gov.nightly_due(self.root)["due"])
        tomorrow = datetime.now(UTC) + timedelta(hours=1)
        gov.record_nightly(self.root, {"decision": "keep_reference"}, now=tomorrow)
        blocked = gov.nightly_due(self.root, now=tomorrow + timedelta(minutes=5))
        self.assertFalse(blocked["due"])
        self.assertIn("Mindestabstand", blocked["reason"])

    def test_drift_alone_can_trigger_a_run(self):
        (self.root / "models" / "crypto_daily.json").write_text("{}", encoding="utf-8")
        gov.freeze_reference(self.root)
        self.assertFalse(gov.nightly_due(self.root)["due"])
        self.assertTrue(gov.nightly_due(self.root, drift_pct=20.0)["due"])
        self.assertFalse(gov.nightly_due(self.root, drift_pct=5.0)["due"])


if __name__ == "__main__":
    unittest.main()
