"""The trainer's final progress event must complete a run even without pipe EOF."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from model_services import ModelServices


class _Child:
    stdin = None

    def __init__(self):
        self.stdout = self._lines()

    @staticmethod
    def _lines():
        yield json.dumps({"type": "progress", "phase": "complete", "percent": 100}) + "\n"
        raise AssertionError("stdout was read past the complete event")

    def wait(self):
        return 0

    def poll(self):
        return 0

    def terminate(self):
        pass

    def kill(self):
        pass


class HistoryCompletionTests(unittest.TestCase):
    def test_complete_event_finishes_without_waiting_for_pipe_close(self):
        with tempfile.TemporaryDirectory() as folder:
            services = ModelServices(Path(folder))
            services.output.mkdir(parents=True, exist_ok=True)
            (services.output / "crypto_daily.json").write_text(
                json.dumps({"status": "complete", "qualified": False}), encoding="utf-8")
            child = _Child()
            with patch.object(services, "_spawn", return_value=child):
                services._history(scope="core", all_models=False)
            self.assertEqual(services.history["status"], "complete")
            self.assertTrue(services.history["message"].startswith("Zeitlich getrennte"))


if __name__ == "__main__":
    unittest.main()
