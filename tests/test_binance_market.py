import json
import threading
import unittest
from concurrent.futures import Future
from unittest.mock import patch

import market


NOW = 1_795_041_453.220
STAMP = 1_795_041_453_000


def product(base="BTC", **changes):
    return {
        "baseAsset": base, "quoteAsset": "EUR", "symbol": f"{base}EUR",
        "status": "TRADING", "isSpotTradingAllowed": True, "orderTypes": ["LIMIT", "MARKET"],
        "filters": [
            {"filterType": "LOT_SIZE", "minQty": "0.001", "stepSize": "0.002"},
            {"filterType": "MARKET_LOT_SIZE", "minQty": "0.003", "stepSize": "0.003"},
            {"filterType": "NOTIONAL", "minNotional": "5"},
        ],
        **changes,
    }


def event(first, last, stamp=STAMP, *, bids=None, asks=None):
    return {"e": "depthUpdate", "s": "BTCEUR", "U": first, "u": last,
            "E": stamp, "b": [] if bids is None else bids, "a": [] if asks is None else asks}


class BinanceCatalogTests(unittest.TestCase):
    def test_metadata_restricts_execution_to_priority_native_eur_spot(self):
        rows = market._binance_catalog({"symbols": [
            product(), product("ADA"), product("ETH", status="BREAK"),
            product("SOL", quoteAsset="USDT"), product("LINK", isSpotTradingAllowed=False),
            product("XRP", orderTypes=["LIMIT"]),
        ]})
        self.assertTrue(rows["BTC"]["eligible"])
        self.assertEqual((rows["BTC"]["min_base"], rows["BTC"]["min_quote"], rows["BTC"]["step"]),
                         (0.003, 5, 0.006))
        self.assertEqual(rows["ADA"]["source"], "price_indication")
        self.assertFalse(rows["ADA"]["eligible"])
        self.assertFalse(rows["ETH"]["eligible"])
        self.assertFalse(rows["XRP"]["eligible"])
        self.assertNotIn("SOL", rows)
        self.assertNotIn("LINK", rows)

    def test_unknown_or_invalid_lot_and_notional_rules_disable_execution(self):
        bad = product(filters=[{"filterType": "LOT_SIZE", "minQty": "NaN", "stepSize": "1"}])
        self.assertFalse(market._binance_catalog({"symbols": [bad]})["BTC"]["eligible"])


class BinanceBookTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = {"lastUpdateId": 100, "bids": [["99", "1"], ["98", "2"]],
                         "asks": [["101", "3"], ["102", "4"]]}
        make_book = getattr(market, "_BinanceBook", None)
        self.assertIsNotNone(make_book, "Binance sequenced book adapter is missing")
        self.book = make_book("BTC", self.snapshot, limit=2)

    def test_snapshot_and_duplicates_never_publish_or_refresh(self):
        self.assertIsNone(self.book.quote)
        self.book.apply(event(98, 100), NOW)
        self.assertIsNone(self.book.quote)
        self.book.apply(event(100, 101), NOW)
        self.assertEqual(self.book.quote["source_ts"], STAMP / 1000)
        self.book.apply(event(101, 101, STAMP + 200), NOW + 0.5)
        self.assertEqual(self.book.quote["received_at"], NOW)
        self.assertEqual(self.book.quote["source_ts"], STAMP / 1000)

    def test_skipped_id_removes_book_until_a_new_snapshot(self):
        self.book.apply(event(101, 101), NOW)
        with self.assertRaises(ValueError):
            self.book.apply(event(103, 103), NOW)
        self.assertIsNone(self.book.quote)
        with self.assertRaises(ValueError):
            self.book.apply(event(104, 104), NOW)

    def test_deeper_updates_preserve_timestamp_and_best_amount_change_refreshes_it(self):
        self.book.apply(event(101, 101), NOW)
        self.book.apply(event(102, 102, STAMP + 100, bids=[["98", "5"]]), NOW + 0.1)
        self.assertEqual(self.book.quote["source_ts"], STAMP / 1000)
        self.book.apply(event(103, 103, STAMP + 200, bids=[["99", "7"]]), NOW + 0.2)
        self.assertEqual((self.book.quote["bid"], self.book.quote["bid_size"]), (99, 7))
        self.assertEqual(self.book.quote["source_ts"], (STAMP + 200) / 1000)

    def test_stale_top_changes_are_not_republished_by_deeper_updates(self):
        self.book.apply(event(101, 101), NOW)
        self.book.apply(event(102, 102, STAMP + 100, bids=[["99", "6"]]), NOW + 5)
        self.assertIsNone(self.book.quote)
        self.book.apply(event(103, 103, STAMP + 5000, bids=[["98", "8"]]), NOW + 5)
        self.assertIsNone(self.book.quote)

    def test_snapshot_boundary_prevents_unknown_levels_becoming_best(self):
        self.book.apply(event(101, 101, bids=[["99", "0"]]), NOW)
        self.assertEqual(self.book.quote["bid"], 98)
        with self.assertRaises(ValueError):
            self.book.apply(event(102, 102, bids=[["98", "0"], ["96", "10"]]), NOW)
        self.assertIsNone(self.book.quote)

    def test_crossed_or_malformed_depth_invalidates_the_book(self):
        self.book.apply(event(101, 101), NOW)
        with self.assertRaises(ValueError):
            self.book.apply(event(102, 102, asks=[["98", "1"]]), NOW)
        self.assertIsNone(self.book.quote)

    def test_malformed_timestamp_invalidates_the_book(self):
        self.book.apply(event(101, 101), NOW)
        with self.assertRaises(ValueError):
            self.book.apply(event(102, 102, stamp=True), NOW)
        self.assertIsNone(self.book.quote)


class BinanceFrameTests(unittest.TestCase):
    def test_worker_bootstraps_after_receiving_an_event_and_clears_gap(self):
        feed = market.MarketFeed()
        stop = feed._stop = threading.Event()
        stream = "btceur@depth@100ms"
        state = market._Stream()
        state.replace(market._binance_catalog({"symbols": [product()]}))
        observed = []
        events = iter([event(100, 100), event(101, 102), event(104, 104)])
        snapshot = {"lastUpdateId": 100, "bids": [["99", "1"]], "asks": [["101", "3"]]}

        class Socket:
            def recv(self, timeout):
                observed.append(feed.snapshot()["quotes"])
                data = next(events, None)
                if data is None:
                    stop.set()
                    raise TimeoutError
                return json.dumps({"stream": stream, "data": data})

        class SnapshotRequests:
            def submit(self, request, url):
                self_url.append(url)
                result = Future()
                result.set_result((snapshot, NOW))
                return result

        self_url = []
        with patch("market.time.time", return_value=NOW), patch("market.PUBLISH_SECONDS", 0):
            feed._read_binance(Socket(), stop, SnapshotRequests(), state, {stream: "BTC"})
        self.assertEqual(len(self_url), 1)
        self.assertIn("symbol=BTCEUR", self_url[0])
        self.assertEqual([len(quotes) for quotes in observed], [0, 0, 1, 0])
        self.assertEqual(observed[2][0]["source_ts"], STAMP / 1000)

    def test_fallback_is_hidden_only_while_timestamped_quote_is_fresh(self):
        feed = market.MarketFeed()
        feed._quotes["Binance"]["BTC"] = {"symbol": "BTC", "ts": NOW - 1}
        feed._indications["Binance"]["BTC"] = {"symbol": "BTC", "received_at": NOW, "source_ts": None}
        with patch("market.time.time", return_value=NOW):
            self.assertEqual(feed.snapshot()["indications"], [])
        with patch("market.time.time", return_value=NOW + 4):
            frame = feed.snapshot()
            self.assertEqual(frame["quotes"], [])
            self.assertIsNone(frame["indications"][0]["source_ts"])


if __name__ == "__main__":
    unittest.main()
