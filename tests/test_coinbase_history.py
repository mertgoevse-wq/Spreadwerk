import hashlib
import json
import unittest
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from coinbase_history import PRODUCTS, SOURCE, discover, fetch_bars
from model_data import DAY
from research_staging import ResearchCancelled


def instrument(base, *, quote="EUR", status="online", **overrides):
    row = {"id": f"{base}-{quote}", "base_currency": base, "quote_currency": quote,
           "status": status, "base_increment": "0.00000001", "min_market_funds": "0.84"}
    row.update(overrides)
    return row


def stamp(day):
    return int(datetime.fromisoformat(day.isoformat()).replace(tzinfo=UTC).timestamp())


def candle(timestamp, volume=9):
    return [timestamp, 10, 15, 11, 14, volume]


class CoinbaseHistoryTest(unittest.TestCase):
    def setUp(self):
        pace = patch("coinbase_history._pace")
        pace.start()
        self.addCleanup(pace.stop)
        self.today = date(2026, 10, 27)

    def test_discover_native_spot_with_provenance_and_restrictions(self):
        raw = json.dumps([
            instrument("BTC"), instrument("ETH", quote="USD"),
            instrument("ZRX", status="delisted"), instrument("DOGE", limit_only=True),
            instrument("FUT", type="future"), instrument("XRP", min_market_funds=None),
            instrument("BAD", id="BTC-EUR"),
        ]).encode()

        def fetch(url, *, max_bytes):
            self.assertEqual(url, PRODUCTS)
            self.assertLessEqual(len(raw), max_bytes)
            return raw

        plans, info = discover({"BTCEUR", "ZRXEUR", "DOGEEUR", "FUTEUR", "XRPEUR"}, self.today, fetch, None)
        self.assertEqual([plan.key for plan in plans], ["Coinbase:BTCEUR", "Coinbase:XRPEUR"])
        bitcoin, xrp = plans
        self.assertEqual(bitcoin.start, date(2015, 1, 26))
        self.assertEqual(bitcoin.end, self.today)
        self.assertEqual(bitcoin.source, SOURCE)
        self.assertEqual(bitcoin.rules, {"min_base": 1e-8, "min_quote": 0.84, "step": 1e-8})
        self.assertIsNone(xrp.rules)
        self.assertEqual(bitcoin.metadata_sha256, hashlib.sha256(raw).hexdigest())
        self.assertEqual(info["unknown_requested_symbols"], ["FUTEUR"])
        historical, _ = discover(None, self.today, fetch, None, include_historical=True)
        self.assertEqual([plan.symbol for plan in historical], ["BTCEUR", "DOGEEUR", "XRPEUR", "ZRXEUR"])
        self.assertIsNone(historical[1].rules)
        self.assertIsNone(historical[-1].rules)

    def plan(self):
        raw = json.dumps([instrument("BTC")]).encode()
        plans, _ = discover(None, self.today, lambda url, **opts: raw, None)
        return plans[0]

    def test_explicit_utc_windows_preserve_sparse_rows_and_exclude_open_bar(self):
        first = self.today - timedelta(days=305)
        urls = []

        def fetch(url, *, max_bytes):
            urls.append(url)
            parsed = urlsplit(url)
            self.assertEqual(parsed.netloc, "api.exchange.coinbase.com")
            self.assertEqual(parsed.path, "/products/BTC-EUR/candles")
            query = parse_qs(parsed.query)
            self.assertEqual(query["granularity"], ["86400"])
            self.assertTrue(query["start"][0].endswith("T00:00:00Z"))
            self.assertTrue(query["end"][0].endswith("T00:00:00Z"))
            start, end = [int(datetime.fromisoformat(query[key][0]).timestamp()) for key in ("start", "end")]
            self.assertLessEqual((end - start) // DAY, 299)
            return json.dumps([candle(end), candle(start + DAY, 0), candle(start),
                               candle(start), candle(start - DAY), [start + 10]]).encode()

        bars, errors, source = fetch_bars(self.plan(), first, self.today, fetch, None)
        self.assertEqual(len(urls), 2)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(bars), [stamp(first), stamp(first) + 299 * DAY])
        self.assertEqual([entry["rejected_rows"] for entry in source["api_responses"]], [3, 3])
        self.assertEqual([entry["out_of_window_rows"] for entry in source["api_responses"]], [2, 2])
        self.assertNotIn(stamp(self.today), bars)
        bar = bars[stamp(first)]
        self.assertEqual((bar.open, bar.high, bar.low, bar.close, bar.volume), (11, 15, 10, 14, 9))

    def test_reports_fetch_failure_even_when_later_window_succeeds(self):
        first = self.today - timedelta(days=305)
        attempts = []

        def fetch(url, *, max_bytes):
            attempts.append(url)
            if len(attempts) == 1:
                raise TimeoutError()
            return json.dumps([candle(stamp(self.today) - DAY)]).encode()

        bars, errors, source = fetch_bars(self.plan(), first, self.today, fetch, None)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(list(bars), [stamp(self.today) - DAY])
        self.assertEqual(errors, [{"url": attempts[0], "error": "TimeoutError"}])
        self.assertEqual(source["api_responses"][0]["url"], attempts[1])

    def test_rate_limit_stops_windows(self):
        first = self.today - timedelta(days=305)
        attempts = []

        def fetch(url, *, max_bytes):
            attempts.append(url)
            raise HTTPError(url, 429, "Slow down", {}, None)

        with patch("coinbase_history._pause") as pause:
            bars, errors, _ = fetch_bars(self.plan(), first, self.today, fetch, None)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(bars, {})
        self.assertEqual(errors, [{"url": attempts[0], "error": "HTTP 429"}])
        pause.assert_called_once()

    def test_cancellation_checked_before_network_access(self):
        plan = self.plan()

        def fetch(url, *, max_bytes):
            self.fail("cancelled request fetched data")

        with self.assertRaises(ResearchCancelled):
            discover(None, self.today, fetch, lambda: True)
        with self.assertRaises(ResearchCancelled):
            fetch_bars(plan, self.today - timedelta(days=7), self.today, fetch, lambda: True)
