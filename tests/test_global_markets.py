import json
import tempfile
import time
import unittest
from pathlib import Path

from global_markets import CATALOG, MAX_BARS, WorldMarkets, parse_chart
from model_features import Bar


def chart_payload(days=300, start=1_600_000_000):
    stamps, rows = [], {"open": [], "high": [], "low": [], "close": [], "volume": [], "adjclose": []}
    for index in range(days):
        price = 100 + index * 0.4
        stamps.append(start + index * 86_400)
        rows["open"].append(price)
        rows["high"].append(price + 1.2)
        rows["low"].append(price - 0.8)
        rows["close"].append(price + 0.3)
        rows["volume"].append(1_000 + index)
        rows["adjclose"].append(price + 0.3)
    return {"chart": {"result": [{"timestamp": stamps,
                                  "indicators": {"quote": [rows],
                                                 "adjclose": [{"adjclose": rows["adjclose"]}]}}]}}


class ParseChartTests(unittest.TestCase):
    def test_parses_sorted_adjusted_bars_and_drops_partial_day(self):
        payload = chart_payload()
        now = payload["chart"]["result"][0]["timestamp"][-1] + 3600
        bars = parse_chart(payload, now=now)
        self.assertEqual(len(bars), 299)
        self.assertTrue(all(isinstance(bar, Bar) for bar in bars))
        self.assertEqual([bar.start for bar in bars], sorted(bar.start for bar in bars))
        self.assertLessEqual(len(bars), MAX_BARS)

    def test_split_adjustment_scales_the_whole_candle(self):
        payload = chart_payload(days=5)
        quote = payload["chart"]["result"][0]["indicators"]["quote"][0]
        adjusted_close = quote["adjclose"][-1]
        # A two-for-one split halves the raw candle while adjclose stays put.
        for key in ("open", "high", "low", "close"):
            quote[key][-1] = quote[key][-1] * 0.5
        bars = parse_chart(payload, now=payload["chart"]["result"][0]["timestamp"][-1] + 10 * 86_400)
        last = bars[-1]
        self.assertAlmostEqual(last.close, adjusted_close)
        self.assertLessEqual(last.low, last.open)
        self.assertGreaterEqual(last.high, last.close)

    def test_rejects_response_without_columns(self):
        with self.assertRaises(ValueError):
            parse_chart({"chart": {"result": []}})


class WorldMarketsTests(unittest.TestCase):
    def test_refresh_writes_bounded_cache_and_snapshot(self):
        calls = []

        def fetcher(symbol):
            calls.append(symbol)
            return parse_chart(chart_payload(), now=time.time() + 10 * 86_400)

        with tempfile.TemporaryDirectory() as directory:
            world = WorldMarkets(Path(directory), fetcher=fetcher, ttl=3600)
            status = world.refresh(symbols=["NVDA", "GC=F"], sleep_seconds=0)
            self.assertEqual(status["ok"], 2)
            self.assertEqual(sorted(calls), ["GC=F", "NVDA"])
            snapshot = world.snapshot()
            self.assertEqual(snapshot["count"], 2)
            self.assertEqual(snapshot["markets"][0]["currency"], "USD")
            dataset = world.dataset(min_bars=100)
            self.assertEqual(set(dataset), {"NVDA", "GC=F"})
            self.assertEqual(dataset["NVDA"][1]["min_quote"], 0.0)
            # A second refresh inside the TTL uses the cache instead of the network.
            before = len(calls)
            status = world.refresh(symbols=["NVDA"], sleep_seconds=0)
            self.assertEqual(status["cached"], 1)
            self.assertEqual(len(calls), before)
            stored = json.loads((Path(directory) / "global" / "NVDA.json").read_text())
            self.assertLessEqual(len(stored["bars"]), MAX_BARS)

    def test_refresh_does_not_delete_shared_research_caches(self):
        def fetcher(symbol):
            return parse_chart(chart_payload(), now=time.time() + 10 * 86_400)

        with tempfile.TemporaryDirectory() as directory:
            global_dir = Path(directory) / "global"
            global_dir.mkdir()
            (global_dir / "earnings.json").write_text(json.dumps({
                "source": "sec-edgar-8k-item-2.02",
                "events": {"NVDA": [{"date": "2025-01-02"}]},
            }))
            (global_dir / "old_symbol.json").write_text(json.dumps({
                "symbol": "OLD", "fetched_at": 1, "bars": [],
            }))
            world = WorldMarkets(Path(directory), fetcher=fetcher, ttl=3600)
            world.refresh(symbols=["NVDA"], sleep_seconds=0)
            self.assertTrue((global_dir / "earnings.json").is_file())
            self.assertFalse((global_dir / "old_symbol.json").is_file())

    def test_catalog_covers_the_world(self):
        categories = {item.category for item in CATALOG}
        self.assertTrue({"Aktien USA", "Aktien Europa", "Indizes", "Rohstoffe", "Devisen"} <= categories)
        symbols = {item.symbol for item in CATALOG}
        self.assertTrue({"NVDA", "GC=F", "^GSPC", "EURUSD=X", "SAP.DE"} <= symbols)


if __name__ == "__main__":
    unittest.main()
