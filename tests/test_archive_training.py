from datetime import UTC, datetime
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from archive_training import _kraken_plans, training_market, training_plan


class ArchiveTrainingTests(TestCase):
    def test_plan_retries_only_unavailable_venues(self):
        available = SimpleNamespace(venue="Coinbase", symbol="BTCEUR", rules={"min_quote": "5"})
        recovered = SimpleNamespace(venue="Bitvavo", symbol="BTCEUR", rules={"min_quote": "5"})
        initial = SimpleNamespace(plans=(available,), coverage={
            "Coinbase": {"status": "historical_api_available"},
            "Bitvavo": {"status": "unavailable"},
        })
        retry = SimpleNamespace(plans=(recovered,), coverage={
            "Bitvavo": {"status": "historical_api_available"},
        })
        with patch("archive_training.discover_plans", side_effect=[initial, retry]) as discover, \
                patch("archive_training._kraken_plans", return_value=([], {"status": "recent_history"})):
            plans, coverage = training_plan()
        self.assertEqual(discover.call_args.kwargs["venues"], ["Bitvavo"])
        self.assertEqual(plans, [recovered, available])
        self.assertEqual(coverage["Bitvavo"]["status"], "historical_api_available")

    def test_kraken_pair_identity_rules_and_current_open_bar(self):
        listing = {"status": "online", "wsname": "XBT/EUR", "ordermin": "0.00006",
                   "costmin": "0.45", "lot_decimals": 8}
        metadata = {"result": {"XXBTZEUR": listing, "XBTUSD": {**listing, "wsname": "XBT/USD"}}}
        with patch("archive_training._kraken_request", return_value=metadata):
            plans, coverage = _kraken_plans(["BTCEUR"])
        self.assertEqual(coverage["maximum_reply_rows"], 720)
        self.assertEqual(len(plans), 1)
        plan = plans[0]
        self.assertEqual((plan.key, plan.pair), ("Kraken:BTCEUR", "XXBTZEUR"))
        self.assertEqual(plan.rules["min_quote"], "0.45")
        end = int(datetime.combine(plan.end, datetime.min.time(), UTC).timestamp())
        values = [[end - offset * 86_400, "100", "110", "90", "105", "100", "1", 1]
                  for offset in range(220, -1, -1)]
        with patch("archive_training._kraken_request", return_value={"result": {"XXBTZEUR": values}}):
            bars, _, source = training_market(plan)
        self.assertEqual(len(bars), 220)
        self.assertEqual(bars[-1].end, end)
        self.assertEqual(source["status"], "recent_history")
