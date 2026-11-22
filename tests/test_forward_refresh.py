import json
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import forward_refresh
from forward_refresh import ForwardRefresh, next_run, state_path


class ForwardRefreshTest(TestCase):
    def test_next_run_waits_for_the_utc_boundary(self):
        before = datetime(2026, 11, 22, 0, 10, tzinfo=UTC)
        after = datetime(2026, 11, 22, 0, 20, tzinfo=UTC)
        self.assertEqual(next_run(before).isoformat(), "2026-11-22T00:15:00+00:00")
        self.assertEqual(next_run(after).isoformat(), "2026-11-23T00:15:00+00:00")

    def test_due_only_after_boundary_and_not_twice(self):
        with TemporaryDirectory() as tmp:
            refresh = ForwardRefresh(tmp)
            self.assertFalse(refresh.due(datetime(2026, 11, 22, 0, 10, tzinfo=UTC)))
            self.assertTrue(refresh.due(datetime(2026, 11, 22, 0, 20, tzinfo=UTC)))
            refresh.state = {"last_success_at": "2026-11-22T00:20:00+00:00"}
            self.assertFalse(refresh.due(datetime(2026, 11, 22, 12, 0, tzinfo=UTC)))
            self.assertTrue(refresh.due(datetime(2026, 11, 23, 0, 16, tzinfo=UTC)))

    def test_abort_is_written_to_the_state_file_without_promotion(self):
        payload = {"status": "abort", "closed_trades": 3,
                   "abort_candidates": ["BTCUSDT"],
                   "promotion_allowed": False, "orders": 0}
        with TemporaryDirectory() as tmp, patch.object(
                forward_refresh, "review", return_value=payload):
            refresh = ForwardRefresh(tmp)
            result = refresh.run_once(datetime(2026, 11, 22, 0, 16, tzinfo=UTC))
            state = json.loads(state_path(tmp).read_text(encoding="utf-8"))
            report = Path(tmp) / "backtests" / "carry-forward.json"
            self.assertTrue(report.is_file())
        self.assertIs(result, payload)
        self.assertEqual(state["abort_candidates"], ["BTCUSDT"])
        self.assertFalse(state["promotion_allowed"])
        self.assertEqual(state["orders"], 0)

    def test_failed_refresh_is_recorded_and_retried_later(self):
        with TemporaryDirectory() as tmp, patch.object(
                forward_refresh, "review", side_effect=OSError("offline")):
            refresh = ForwardRefresh(tmp)
            result = refresh.run_once(datetime(2026, 11, 22, 0, 16, tzinfo=UTC))
            self.assertEqual(result["status"], "error")
            self.assertFalse(refresh.due(datetime(2026, 11, 22, 0, 30, tzinfo=UTC)))
            self.assertTrue(refresh.due(datetime(2026, 11, 22, 1, 0, tzinfo=UTC)))
            state = json.loads(state_path(tmp).read_text(encoding="utf-8"))
        self.assertIn("offline", state["last_error"])
        self.assertFalse(state["promotion_allowed"])
