import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from lifecycle import Lifecycle


class LifecycleTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        for name in ("paper.db", "qualification-v1.db"):
            with closing(sqlite3.connect(self.data / name)) as db, db:
                db.execute("CREATE TABLE history (id INTEGER PRIMARY KEY, value TEXT)")
                db.execute("INSERT INTO history(value) VALUES ('keep')")
        (self.data / "models").mkdir()
        (self.data / "models" / "keep.pt").write_bytes(b"model")
        (self.data / "models" / "training_ledger.jsonl").write_text('{"run":1}\n', encoding="utf-8")
        (self.data / "models" / "old.log").write_text("x" * (3 * 1024 * 1024), encoding="utf-8")
        old = self.data / "models" / "old.tmp"
        old.write_text("old", encoding="utf-8")
        os.utime(old, (1, 1))
        (self.data / "models" / "fresh.tmp").write_text("fresh", encoding="utf-8")
        (self.data / "autopilot" / "tmp").mkdir(parents=True)
        old_auto = self.data / "autopilot" / "tmp" / "old.tmp"
        old_auto.write_text("old", encoding="utf-8")
        os.utime(old_auto, (1, 1))
        (self.data / "cache" / "router").mkdir(parents=True)
        cache = self.data / "cache" / "router" / "old.json"
        cache.write_text("{}", encoding="utf-8")
        os.utime(cache, (1, 1))
        (self.data / "provider_profiles.json").write_text("{}", encoding="utf-8")
        self.lifecycle = Lifecycle(self.data)

    def test_cleanup_deletes_only_expired_temporary_files(self):
        result = self.lifecycle.cleanup(staging_allowed=False)
        self.assertFalse((self.data / "models" / "old.tmp").exists())
        self.assertTrue((self.data / "models" / "fresh.tmp").exists())
        self.assertTrue((self.data / "models" / "keep.pt").exists())
        self.assertTrue((self.data / "models" / "training_ledger.jsonl").exists())
        self.assertTrue((self.data / "paper.db").exists())
        self.assertTrue((self.data / "qualification-v1.db").exists())
        self.assertTrue((self.data / "provider_profiles.json").exists())
        self.assertGreater(result["freed_bytes"], 0)
        self.assertTrue(result["rotated"])
        self.assertTrue((self.data / "models" / "old.log.1").exists())
        manifest = json.loads((self.data / "lifecycle.json").read_text(encoding="utf-8"))
        classes = {entry["path"]: entry["class"] for entry in manifest["entries"]}
        self.assertEqual(classes["paper.db"], "protected")
        self.assertEqual(classes["models/keep.pt"], "protected")

    def test_backup_and_integrity_restore_path(self):
        result = self.lifecycle.backup()
        self.assertTrue(result["verified"], result)
        self.assertEqual(len(result["created"]), 2)
        created = result["created"][0]["path"]
        checked = self.lifecycle.restore_test(created)
        self.assertEqual(checked["integrity"], "ok")
        self.assertFalse(checked["restored"])
        with self.assertRaises(ValueError):
            self.lifecycle.restore_test("../outside.db")

    def test_autopilot_reports_and_history_are_bounded(self):
        cycles = self.data / "autopilot" / "cycles"
        cycles.mkdir(parents=True)
        for index in range(4):
            path = cycles / f"c{index}.json"
            path.write_text("{}", encoding="utf-8")
            os.utime(path, (index + 1, index + 1))
        history = self.data / "autopilot" / "history.jsonl"
        history.write_text("\n".join(f"line{index}" for index in range(6)) + "\n",
                          encoding="utf-8")
        self.lifecycle.cleanup(staging_allowed=False, autopilot_keep=2, history_keep=3)
        self.assertEqual(sorted(path.name for path in cycles.glob("*.json")),
                         ["c2.json", "c3.json"])
        self.assertEqual(history.read_text(encoding="utf-8").splitlines(),
                         ["line3", "line4", "line5"])

    def test_quota_and_manifest(self):
        manifest = self.lifecycle.scan()
        self.assertGreater(manifest["total_bytes"], 0)
        small = Lifecycle(self.data, quota_bytes=1).scan()
        self.assertFalse(small["quota_ok"])
        self.assertEqual(small["quota_bytes"], 1)
