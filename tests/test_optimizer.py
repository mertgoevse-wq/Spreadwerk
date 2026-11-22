import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from app import Application
from research import ResearchCancelled


class OptimizerTests(unittest.TestCase):
    def test_all_archive_scope_publishes_progress_and_disables_only_future_jobs(self):
        completed = Event()

        def research(_path, *, sample_months, full, progress, cancel, **_):
            self.assertIsNone(sample_months)
            self.assertTrue(full)
            progress({"phase": "training", "percent": 30, "pending_from": "2026-10-01"})
            completed.set()
            cancel.wait(5)
            error = ResearchCancelled()
            error.cleanup = {"verified": True, "remaining": 0}
            raise error

        with TemporaryDirectory() as tmp, patch("app.run_research", side_effect=research):
            app = Application(Path(tmp), {})
            self.assertEqual(app.command("/api/optimize", {"scope": "all"})[0], 202)
            self.assertTrue(completed.wait(3))
            state = app.snapshot()
            # Enabling research no longer starts the single paper account.
            self.assertTrue(state["optimizer"]["enabled"])
            self.assertFalse(state["paper_running"])
            self.assertEqual(state["research"]["progress"]["percent"], 30)
            self.assertEqual(app.command("/api/optimize", {"enabled": False})[0], 202)
            self.assertFalse(app.research_cancel.is_set())
            self.assertEqual(app.command("/api/research/cancel", {})[0], 202)
            app.research_thread.join(4)
            self.assertFalse(app.research_thread.is_alive())
            self.assertEqual(app.snapshot()["research"]["cleanup"]["remaining"], 0)
            self.assertFalse(Application(Path(tmp), {}).optimizer["enabled"])
