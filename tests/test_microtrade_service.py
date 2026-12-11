import tempfile
import unittest
from pathlib import Path
from time import time

from app import Application
from paper_live import PaperLive


def quote_rows(price):
    half = price * 0.0001
    return [{"venue": "Kraken", "symbol": "BTC", "bid": price - half,
             "ask": price + half, "ts": time()}]


class PaperLiveMicrotradeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ticks_delegate_to_the_micro_policy_when_it_is_active(self):
        live = PaperLive(self.dir, budget_eur=100, max_positions=5, max_share=0.1,
                         quotes=lambda: quote_rows(1_000.0))
        try:
            live.start_microtrade(lambda: quote_rows(1_000.0))
            self.assertTrue(live.microtrade.active)
            self.assertTrue(live.running)
            report = live.tick(quote_rows(1_000.0))
            self.assertIn("opened", report)
            self.assertEqual(report["paper_only"], True)
            self.assertEqual(live.tick(quote_rows(999.0))["order_permission"], False)
            snapshot = live.snapshot()
            self.assertEqual(snapshot["mode"], "MICROTRADE")
            self.assertTrue(snapshot["microtrade"]["active"])
        finally:
            live.stop_microtrade()
        self.assertFalse(live.microtrade.active)
        self.assertEqual(live.snapshot()["mode"], "TICKETS")

    def test_configuration_from_settings_reaches_the_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp), {"microtrade": {"ticket_share": 0.01,
                                                         "max_positions": 7,
                                                         "autostart": True}})
            micro = app.paper_live.microtrade
        self.assertEqual(micro.config.ticket_share, 0.01)
        self.assertEqual(micro.config.max_positions, 7)

    def test_api_start_stop_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp), {})
            status, payload = app.command("/api/microtrade", {"action": "start"})
            self.assertEqual(status, 202)
            self.assertTrue(payload["microtrade"]["active"])
            self.assertEqual(app.snapshot()["microtrade"]["active"], True)
            status, payload = app.command("/api/microtrade", {"action": "kill"})
            self.assertEqual(status, 202)
            self.assertTrue(payload["microtrade"]["halted"])
            status, payload = app.command("/api/microtrade",
                                          {"action": "reset", "confirm": "falsch"})
            self.assertEqual(status, 409)
            self.assertIn("MIKRO-NEUSTART", payload["message"])
            status, payload = app.command("/api/microtrade",
                                          {"action": "reset", "confirm": "MIKRO-NEUSTART"})
            self.assertEqual(status, 200)
            self.assertFalse(payload["microtrade"]["halted"])
            status, payload = app.command("/api/microtrade", {"action": "stop"})
            self.assertEqual(status, 202)
            self.assertFalse(payload["microtrade"]["active"])
            self.assertFalse(app.snapshot()["paper_running"])

    def test_unknown_action_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(Path(tmp), {})
            status, payload = app.command("/api/microtrade", {"action": "buy"})
        self.assertEqual(status, 400)
        self.assertIn("Unbekannte", payload["message"])


if __name__ == "__main__":
    unittest.main()
