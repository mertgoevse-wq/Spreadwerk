import unittest
from datetime import date
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

import orderbook_lab
from orderbook_lab import contiguous_bars, minute_bars
from research import SECOND, _quote_events


class OrderBookLabTests(unittest.TestCase):
    def test_receiver_minutes_and_native_quote_features_without_carry(self):
        rows = StringIO(
            "exchange,symbol,timestamp,local_timestamp,ask_amount,ask_price,bid_price,bid_amount\n"
            "binance,BTCEUR,300000001,60000001,1,101,99,3\n"
            "binance,BTCEUR,300000001,119999999,3,104,102,1\n"
            "binance,BTCEUR,300000001,120000000,0,110,109,1\n"
            "binance,BTCEUR,300000001,180000000,2,99,97,2\n"
            "binance,BTCEUR,300000001,240000000,2,100,98,2\n"
        )
        counts = {"updates": 0, "invalid_books": 0}
        events = _quote_events(rows, "binance", "BTC", 0, 300 * SECOND, counts, None)
        bars = list(minute_bars(events))

        self.assertEqual(counts, {"updates": 5, "invalid_books": 1})
        self.assertEqual([(bar.start, bar.end) for bar in bars], [(60, 120), (180, 240), (240, 300)])
        first = bars[0]
        self.assertEqual((first.open, first.high, first.low, first.close), (100, 103, 100, 103))
        self.assertEqual(first.volume, 2)
        self.assertAlmostEqual(first.spread_bps, (2 / 100 + 2 / 103) * 5000)
        self.assertEqual(first.imbalance, 0)
        self.assertEqual(contiguous_bars(bars), bars[1:])

    def test_equal_windows_select_earliest_instead_of_looking_at_returns(self):
        quotes = [(60 * SECOND, (101, 100, 1, 1)), (180 * SECOND, (200, 100, 1, 1))]
        bars = list(minute_bars(quotes))
        self.assertEqual(contiguous_bars(bars), bars[:1])
        self.assertEqual(contiguous_bars([]), [])

    def test_latest_sample_reuses_only_a_valid_same_day_artifact(self):
        day = date(2026, 8, 1)
        with TemporaryDirectory() as folder:
            base = Path(folder)
            output = base / "models"
            output.mkdir()
            artifact = b"local model"
            digest = sha256(artifact).hexdigest()
            model = output / f"{digest[:24]}.lightgbm.txt"
            model.write_bytes(artifact)
            report = {
                "status": "complete", "profile": "crypto_orderbook_1m", "recipe_version": 1,
                "source": {"archive_date_utc": day.isoformat()},
                "coverage": {"selected_minutes": 1440},
                "cleanup": {"verified": True, "remaining": 0},
                "markets": [{"symbol": "BTCEUR", "artifact": model.name, "model_sha256": digest}],
            }
            (output / "crypto_orderbook_1m.json").write_text(json.dumps(report), encoding="utf-8")
            with patch("orderbook_lab._sample_days", return_value=(day,)), patch(
                "orderbook_lab.run", return_value={"status": "complete"}
            ) as train:
                self.assertTrue(orderbook_lab.run_latest(base)["reused"])
                train.assert_not_called()
                model.write_bytes(b"broken")
                self.assertFalse(orderbook_lab.run_latest(base)["reused"])
                train.assert_called_once_with(base, day, output=output)

    def test_latest_archive_http_failure_is_explicit(self):
        day = date(2026, 8, 1)
        with TemporaryDirectory() as folder, patch(
            "orderbook_lab._sample_days", return_value=(day,)
        ), patch("orderbook_lab._archive", side_effect=HTTPError("", 503, "busy", {}, None)):
            status = orderbook_lab.run_latest(Path(folder))
        self.assertEqual(status["status"], "unavailable")
        self.assertEqual(status["source"]["archive_date_utc"], day.isoformat())
        self.assertIn("503", status["error"])
