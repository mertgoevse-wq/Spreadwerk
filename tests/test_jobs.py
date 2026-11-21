import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from jobs import (CANCELLED, COMPLETED, FAILED, QUEUED, RUNNING, JobQueue)


class JobQueueTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "jobs.db"
        self.queue = JobQueue(self.path)

    def test_dependencies_order_and_persistence(self):
        cycle, ids = self.queue.create_cycle("core", False, False, [
            {"key": "data", "kind": "data_check"},
            {"key": "train", "kind": "train", "depends_on": ["data"]},
        ])
        first = self.queue.claim()
        self.assertEqual(first["kind"], "data_check")
        self.assertIsNone(self.queue.claim())
        self.queue.finish(first["id"], COMPLETED, result={"ok": True})
        second = self.queue.claim()
        self.assertEqual(second["kind"], "train")
        self.queue.finish(second["id"], COMPLETED)
        self.assertTrue(self.queue.cycle_complete(cycle))
        self.assertEqual(self.queue.cycle_state(cycle), "READY")
        reopened = JobQueue(self.path)
        self.assertEqual(reopened.cycle_state(cycle), "READY")
        self.assertEqual(len(reopened.jobs(cycle)), 2)

    def test_resource_lock_is_exclusive_and_released(self):
        self.queue.create_cycle("core", False, False, [
            {"key": "a", "kind": "research", "resource": "archive-staging"},
            {"key": "b", "kind": "train", "resource": "archive-staging"},
        ])
        first = self.queue.claim()
        self.assertEqual(first["kind"], "research")
        self.assertIsNone(self.queue.claim())
        self.queue.finish(first["id"], COMPLETED)
        second = self.queue.claim()
        self.assertEqual(second["kind"], "train")

    def test_pause_blocks_claim_and_resume_releases(self):
        self.queue.create_cycle("core", False, False, [{"key": "data", "kind": "data_check"}])
        self.queue.set_paused(True)
        self.assertIsNone(self.queue.claim())
        self.queue.set_paused(False)
        self.assertEqual(self.queue.claim()["kind"], "data_check")

    def test_cancel_queued_and_running(self):
        cycle, _ = self.queue.create_cycle("core", False, False, [
            {"key": "a", "kind": "data_check"},
            {"key": "b", "kind": "train"},
        ])
        running = self.queue.claim()
        self.queue.request_cancel(running["id"])
        self.assertTrue(self.queue.cancellation_requested(running["id"]))
        self.queue.finish(running["id"], CANCELLED)
        pending = self.queue.claim()
        self.queue.request_cancel(pending["id"])
        self.assertTrue(self.queue.cancellation_requested(pending["id"]))
        self.queue.finish(pending["id"], CANCELLED)
        self.assertEqual(self.queue.job(pending["id"])["state"], CANCELLED)
        self.assertTrue(self.queue.cycle_complete(cycle))

    def test_cancelled_cycle_reports_stopped_not_failed(self):
        cycle, _ = self.queue.create_cycle("core", False, False, [
            {"key": "a", "kind": "data_check"},
            {"key": "b", "kind": "train"},
        ])
        first = self.queue.claim()
        self.queue.finish(first["id"], COMPLETED)
        second = self.queue.claim()
        self.queue.finish(second["id"], CANCELLED)
        self.assertEqual(self.queue.cycle_state(cycle), "STOPPED")
        self.assertTrue(self.queue.cycle_complete(cycle))

    def test_a_failed_job_still_outranks_a_cancelled_one(self):
        cycle, _ = self.queue.create_cycle("core", False, False, [
            {"key": "a", "kind": "train"},
            {"key": "b", "kind": "report", "depends_on": ["a"]},
        ])
        first = self.queue.claim()
        self.queue.finish(first["id"], FAILED, error="boom")
        self.queue.claim()
        self.assertEqual(self.queue.cycle_state(cycle), "FAILED")

    def test_opening_queue_without_recovery_never_requeues_a_live_job(self):
        self.queue.create_cycle("core", False, False, [{"key": "data", "kind": "data_check"}])
        running = self.queue.claim()
        observer = JobQueue(self.path)
        self.assertEqual(observer.job(running["id"])["state"], RUNNING)
        recovered = JobQueue(self.path, recover=True)
        self.assertEqual(recovered.job(running["id"])["state"], QUEUED)

    def test_restart_requeues_running_job(self):
        self.queue.create_cycle("core", False, False, [{"key": "data", "kind": "data_check"}])
        running = self.queue.claim()
        self.assertEqual(running["state"], RUNNING)
        reopened = JobQueue(self.path, recover=True)
        recovered = reopened.job(running["id"])
        self.assertEqual(recovered["state"], QUEUED)
        self.assertIsNone(reopened.get_meta("paused"))
        claimed = reopened.claim()
        self.assertEqual(claimed["id"], running["id"])

    def test_failed_dependency_cancels_follower(self):
        cycle, _ = self.queue.create_cycle("core", False, False, [
            {"key": "a", "kind": "train"},
            {"key": "b", "kind": "report", "depends_on": ["a"]},
        ])
        first = self.queue.claim()
        self.queue.finish(first["id"], FAILED, error="boom")
        follower = [job for job in self.queue.jobs(cycle) if job["kind"] == "report"][0]
        self.queue.claim()
        follower = self.queue.job(follower["id"])
        self.assertEqual(follower["state"], CANCELLED)
        self.assertIn("Vorgänger", follower["error"])
