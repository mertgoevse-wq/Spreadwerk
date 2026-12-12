"""The health endpoint is the contract for watchdog, desktop and ops."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import urlopen

from app import HOST, Application, Handler, Server, load_settings
from demo_mode import DemoFeed
from version import __version__


def paper_live(tmp: Path):
    from paper_live import PaperLive

    live = PaperLive(tmp)
    live.engine.fund(100.0)
    return live


class HealthPayloadTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="spreadwerk-health-")
        self.data = Path(self.folder.name) / "data"
        self.data.mkdir(parents=True)
        self.app = Application(self.data, load_settings(None), feed=DemoFeed(), offline=True)

    def tearDown(self):
        self.app.stop()
        self.folder.cleanup()

    def test_health_reports_version_mode_and_registration(self):
        payload = self.app.health()
        self.assertEqual(payload["app"], "spreadwerk")
        self.assertEqual(payload["version"], __version__)
        self.assertEqual(payload["mode"], "PAPER_ONLY")
        self.assertTrue(payload["paper_only"])
        self.assertFalse(payload["order_permission"])
        self.assertTrue(payload["demo"])
        self.assertEqual(Path(payload["data_dir"]), self.data)
        self.assertIn("registration", payload)
        self.assertFalse(payload["registration"]["registered"])

    def test_http_health_answers_with_the_same_payload(self):
        server = Server((HOST, 0), Handler)
        server.application = self.app
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            url = f"http://{HOST}:{server.server_port}/api/health"
            with urlopen(url, timeout=5) as response:
                self.assertEqual(response.status, 200)
                payload = json.load(response)
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=5)
        self.assertEqual(payload["version"], __version__)
        self.assertTrue(payload["paper_only"])
        self.assertEqual(payload["mode"], "PAPER_ONLY")

    def test_health_is_cached_for_two_seconds(self):
        first = self.app.health()
        second = self.app.health()
        self.assertEqual(first["last_tick"], second["last_tick"])


class FlattenTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="spreadwerk-flatten-")
        self.data = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def test_flatten_sells_only_at_a_fresh_bid(self):
        live = paper_live(self.data)
        live.account.buy("Kraken:BTC", "EUR", "BTC", 10.0, 100.0)
        live._quotes = lambda: [{"venue": "Kraken", "symbol": "BTC", "bid": 101.0,
                                 "ask": 101.5, "ts": time.time()}]
        result = live.flatten_all()
        self.assertEqual(len(result["closed"]), 1)
        self.assertEqual(result["skipped"], [])
        self.assertEqual(live.account.position_count(), 0)
        self.assertEqual(result["snapshot"]["paper_only"], True)

    def test_flatten_skips_a_position_without_a_quote(self):
        live = paper_live(self.data)
        live.account.buy("Kraken:BTC", "EUR", "BTC", 10.0, 100.0)
        live._quotes = lambda: []
        result = live.flatten_all()
        self.assertEqual(result["closed"], [])
        self.assertEqual(result["skipped"][0]["market"], "Kraken:BTC")
        self.assertEqual(live.account.position_count(), 1)


if __name__ == "__main__":
    unittest.main()
