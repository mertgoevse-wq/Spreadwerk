from datetime import UTC, datetime
from unittest import TestCase
from unittest.mock import patch

from archive_training import _kraken_plans, training_market


class ArchiveTrainingTests(TestCase):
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
