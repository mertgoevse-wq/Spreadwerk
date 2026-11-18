import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import Application
from model_advisor import advice
from providers import ProviderConfig, ProviderError


class ModelAdvisorTests(unittest.TestCase):
    def test_accepts_a_single_fenced_json_reply_from_a_local_model(self):
        reply = '```json\n{"action":"HOLD","message":"Beide Datenfeeds sind aktiv."}\n```'
        with patch("model_advisor.chat_completion", return_value=reply):
            self.assertEqual(advice(ProviderConfig.ollama("local"), {}),
                             ("HOLD", "Beide Datenfeeds sind aktiv."))

    def test_rejects_unsupported_actions_even_inside_json(self):
        with patch("model_advisor.chat_completion", return_value='{"action":"BUY","message":"Kaufen"}'):
            with self.assertRaises(ProviderError):
                advice(ProviderConfig.ollama("local"), {})

    def test_accepts_a_paired_route_recommendation(self):
        payload = '{"action":"BUY_SELL","message":"Geeignete Route.","route":["BTC","Kraken","Coinbase"]}'
        with patch("model_advisor.chat_completion", return_value=payload):
            self.assertEqual(advice(ProviderConfig.ollama("local"), {}),
                             ("BUY_SELL", "Geeignete Route.", ("BTC", "Kraken", "Coinbase")))

    def test_automatic_pause_requires_a_persistent_feed_problem(self):
        with TemporaryDirectory() as folder, patch("app.advice", return_value=("PAUSE", "Feed prüfen.")):
            app = Application(Path(folder), {}, running=True)
            app.ai["automatic"] = True
            app._analyze({"feed_alert": False}, True, app.revision)
            self.assertTrue(app.running)
            app.last_complete_feed = time.monotonic() - 16
            app._analyze({"feed_alert": True}, True, app.revision)
            self.assertFalse(app.running)
