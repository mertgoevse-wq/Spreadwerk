"""The pre-registration is written once, hashed, and checked against config."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from preregistration import (digest, load_registration, register, registration_path,
                             status, verify)

SETTINGS = {"microtrade": {"entry_z": 1.5, "max_ticket_eur": 25.0}}


class RegistrationTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="spreadwerk-prereg-")
        self.data = Path(self.folder.name) / "data"
        self.data.mkdir(parents=True)

    def tearDown(self):
        self.folder.cleanup()

    def test_registration_is_written_once_and_keeps_its_hash(self):
        first = register(self.data, settings=SETTINGS,
                         started_at="2026-12-12T00:00:00+00:00")
        second = register(self.data, settings={"microtrade": {"entry_z": 4.0}})
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["registration"]["hash"], second["registration"]["hash"])

    def test_hash_covers_the_canonical_document(self):
        payload = register(self.data, settings=SETTINGS)["registration"]
        self.assertEqual(payload["hash"], digest(payload["document"]))
        self.assertEqual(len(payload["hash"]), 64)

    def test_tampering_breaks_the_hash(self):
        register(self.data, settings=SETTINGS)
        path = registration_path(self.data)
        stored = json.loads(path.read_text(encoding="utf-8"))
        stored["document"]["parameters"]["entry_z"] = 0.5
        path.write_text(json.dumps(stored), encoding="utf-8")
        verdict = verify(self.data, settings=SETTINGS)
        self.assertFalse(verdict["verified"])
        self.assertFalse(verdict["hash_matches"])

    def test_changed_config_is_reported_parameter_by_parameter(self):
        register(self.data, settings=SETTINGS)
        verdict = verify(self.data, settings={"microtrade": {"entry_z": 2.0}})
        self.assertFalse(verdict["verified"])
        self.assertEqual(verdict["mismatches"], ["entry_z"])

    def test_status_counts_policy_trades_and_inherited_tickets_separately(self):
        register(self.data, settings=SETTINGS,
                 started_at="2026-12-12T00:00:00+00:00")
        (self.data / "microtrade-state.json").write_text(json.dumps({
            "journal": [{"adopted": True}, {"adopted": True}, {"adopted": False}],
        }), encoding="utf-8")
        payload = status(self.data, settings=SETTINGS,
                         now=datetime(2026, 12, 22, tzinfo=UTC))
        self.assertEqual(payload["closed_trades"], 1)
        self.assertEqual(payload["inherited_trades"], 2)
        self.assertEqual(payload["days_elapsed"], 10)
        self.assertEqual(payload["days_remaining"], 20)
        self.assertFalse(payload["promotion_allowed"])

    def test_unregistered_status_is_honest(self):
        payload = status(self.data, settings=SETTINGS)
        self.assertFalse(payload["registered"])
        self.assertIsNone(load_registration(self.data))


if __name__ == "__main__":
    unittest.main()
