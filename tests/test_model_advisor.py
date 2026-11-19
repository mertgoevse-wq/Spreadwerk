import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import Application
from model_advisor import _extract_json_text, advice, select_paper_route, training_review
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

    def test_automatic_route_advice_skips_network_without_an_eligible_route(self):
        with TemporaryDirectory() as folder, patch("app.select_paper_route") as chooser:
            app = Application(Path(folder), {}, running=True)
            app.provider = ProviderConfig.ollama("local")
            app._request_ai(True)
            chooser.assert_not_called()
            self.assertTrue(app.running)
            self.assertEqual((app.ai["action"], app.ai["execution_role"]), ("HOLD", "local_rules"))

    def test_fast_provider_is_limited_to_an_existing_route_and_short_request(self):
        route = {"symbol": "BTC", "buy": "Kraken", "sell": "Coinbase", "net_bps": 50}
        with patch("model_advisor.chat_completion", return_value='{"index":0}') as request:
            self.assertEqual(select_paper_route(ProviderConfig.ollama("local"), [route])[2],
                             ("BTC", "Kraken", "Coinbase"))
            self.assertEqual(request.call_args.args[0].timeout, 3)
            self.assertEqual(request.call_args.kwargs["max_tokens"], 64)
        for invalid in ('{"index":1}', '{"index":true}', '{"index":0,"order":true}'):
            with patch("model_advisor.chat_completion", return_value=invalid), self.assertRaises(ProviderError):
                select_paper_route(ProviderConfig.ollama("local"), [route])

    def test_manual_market_analysis_uses_the_assigned_analyst(self):
        with TemporaryDirectory() as folder:
            app = Application(Path(folder), {})
            app.provider = ProviderConfig.ollama("fast")
            analyst = ProviderConfig.ollama("analyst")
            with patch.object(app.providers, "role_config", return_value=("Analyse", analyst)) as role, patch("app.Thread") as worker:
                app._request_ai(False)
            role.assert_called_once_with("analyst", assigned_only=True)
            self.assertEqual(worker.call_args.kwargs["args"][-1], analyst)
            self.assertEqual(app.ai["execution_role"], "analyst")

    def test_extract_json_text_strips_think_blocks_fences_and_surrounding_prose(self):
        raw = "<think>\nReasoning with {\"ignored\": true}\n</think>\nHier ist das JSON:\n```json\n{\"verdict\":\"KEEP_PAPER\",\"summary\":\"Stabil im Papierbetrieb.\",\"actions\":[\"Weiter beobachten\"]}\n```\nEnde."
        self.assertEqual(
            json.loads(_extract_json_text(raw))["verdict"],
            "KEEP_PAPER",
        )
        cfg = ProviderConfig.ollama("local")
        with patch("model_advisor.chat_completion", return_value=raw):
            review = training_review(cfg, {"mode": "PAPER_ONLY"})
        self.assertEqual(review["verdict"], "KEEP_PAPER")
        self.assertEqual(review["actions"], ["Weiter beobachten"])

        route = {"symbol": "BTC", "buy": "Kraken", "sell": "Coinbase", "net_bps": 50}
        with patch("model_advisor.chat_completion", return_value="<think>check route 0</think>\nResult: {\"index\": 0}"):
            self.assertEqual(select_paper_route(cfg, [route])[2], ("BTC", "Kraken", "Coinbase"))

        with patch("model_advisor.chat_completion", return_value="Thinking... </think>\n{\"action\":\"HOLD\",\"message\":\"Alles ruhig.\"}\nDone."):
            self.assertEqual(advice(cfg, {}), ("HOLD", "Alles ruhig."))
