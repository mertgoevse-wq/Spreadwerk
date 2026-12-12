"""Service operations: heartbeat, lock cleanup, autostart, command line."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import heartbeat
import service_ops as ops


class HeartbeatTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="spreadwerk-heartbeat-")
        self.data = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def test_write_read_and_age(self):
        heartbeat.write(self.data, {"last_loop_at": 123.0})
        payload = heartbeat.read(self.data)
        self.assertEqual(payload["last_loop_at"], 123.0)
        self.assertEqual(payload["pid"], os.getpid())
        self.assertFalse(heartbeat.is_stale(self.data, now=payload["ts"] + 1))
        self.assertTrue(heartbeat.is_stale(self.data, now=payload["ts"] + 1_000))

    def test_missing_file_is_stale_and_readable(self):
        self.assertIsNone(heartbeat.read(self.data))
        self.assertTrue(heartbeat.is_stale(self.data))
        self.assertIsNone(heartbeat.age(self.data))


class LockTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="spreadwerk-lock-")
        self.data = Path(self.folder.name)
        (self.data / "spreadwerk.lock").write_bytes(b"")

    def tearDown(self):
        self.folder.cleanup()

    def test_free_lock_file_is_removed(self):
        self.assertTrue(ops.clear_stale_lock(self.data))
        self.assertFalse((self.data / "spreadwerk.lock").exists())

    def test_held_lock_file_is_kept(self):
        path = self.data / "spreadwerk.lock"
        with path.open("a+b") as handle:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertFalse(ops.clear_stale_lock(self.data))
            self.assertTrue(path.exists())
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_UN)
        self.assertTrue(ops.clear_stale_lock(self.data))


class AutostartTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="spreadwerk-autostart-")
        self.root = Path(self.folder.name)
        self.data = self.root / "data"
        self.startup = self.root / "startup"

    def tearDown(self):
        self.folder.cleanup()

    def test_install_is_idempotent_and_removable(self):
        first = ops.install_autostart(data_dir=self.data, folder=self.startup)
        second = ops.install_autostart(data_dir=self.data, folder=self.startup)
        self.assertTrue(first["path"].endswith("Spreadwerk Dienst.cmd"))
        self.assertEqual(first["hash"], second["hash"])
        self.assertFalse(second["changed"])
        text = Path(first["path"]).read_text(encoding="utf-8")
        self.assertNotIn("\r\r\n", text)
        self.assertIn("--loop", text)
        self.assertTrue(ops.autostart_info(data_dir=self.data, folder=self.startup)["installed"])
        self.assertTrue(ops.remove_autostart(data_dir=self.data, folder=self.startup)["removed"])
        self.assertFalse(Path(first["path"]).exists())

    def test_foreign_file_with_the_same_name_is_not_deleted(self):
        self.startup.mkdir(parents=True)
        target = self.startup / "Spreadwerk Dienst.cmd"
        target.write_text("@echo off\r\nrem something else\r\n", encoding="utf-8")
        self.assertFalse(ops.remove_autostart(data_dir=self.data, folder=self.startup)["removed"])
        self.assertTrue(target.exists())

    def test_service_command_stays_paper_only(self):
        command = ops.service_command(root=ROOT, data_dir=self.data, port=8799)
        text = " ".join(command)
        self.assertIn("app.py", text)
        self.assertIn("--microtrade", text)
        self.assertIn("8799", text)
        self.assertNotIn("live", text.lower())


ROOT = Path(__file__).resolve().parent.parent


if __name__ == "__main__":
    unittest.main()
