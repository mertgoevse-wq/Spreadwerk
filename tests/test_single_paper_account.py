import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import Application
from paper_live import PaperLive


class SinglePaperAccountTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.live = PaperLive(Path(self.tmp.name), budget_eur=100,
                              max_positions=5, max_share=0.1)

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def test_snapshot_exposes_history_and_booked_trades(self):
        self.live.account.deposit("EUR", 100)
        self.live.account.buy("Kraken:BTC", "EUR", "BTC", 10.0, 100.0)
        snapshot = self.live.snapshot()
        self.assertEqual(len(snapshot["history"]), 1)
        self.assertEqual(snapshot["trades"][0]["side"], "BUY")
        self.assertEqual(snapshot["trades"][0]["symbol"], "BTC")
        self.assertAlmostEqual(snapshot["history"][0]["equity_eur"],
                               snapshot["equity_eur"], places=6)

    def test_application_exposes_the_paper_account_as_the_only_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp), {})
            snapshot = app.snapshot()
        self.assertEqual(snapshot["account"]["paper_live"], True)
        self.assertEqual(snapshot["account"]["equity_eur"],
                         snapshot["paper_live"]["equity_eur"])
        self.assertEqual(snapshot["paper_running"], snapshot["paper_live"]["running"])

    def test_live_gate_reads_the_paper_account_not_the_frozen_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp), {})
            with patch.object(app.account, "snapshot",
                              return_value={"max_drawdown_pct": 99.0}):
                status, payload = app.command("/api/live-gate", {"armed": False})
        gates = {gate["id"]: gate for gate in payload["gates"]}
        self.assertEqual(status, 200)
        self.assertTrue(gates["drawdown_within_limit"]["passed"])
        self.assertIn("0.00 %", gates["drawdown_within_limit"]["detail"])

    def test_agent_metrics_use_the_paper_running_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp), {})
            snapshot = app.snapshot()
            metrics = app._safe_agent_metrics(snapshot)
        self.assertEqual(metrics["paper_running"], snapshot["paper_running"])

    def test_history_is_rate_limited_but_marks_a_material_change(self):
        self.live.account.deposit("EUR", 100)
        first = self.live.snapshot()
        second = self.live.snapshot()
        self.assertEqual(len(first["history"]), 1)
        self.assertEqual(len(second["history"]), 1)
        self.live._last_equity_record = 0.0
        third = self.live.snapshot()
        self.assertEqual(len(third["history"]), 2)


if __name__ == "__main__":
    unittest.main()
