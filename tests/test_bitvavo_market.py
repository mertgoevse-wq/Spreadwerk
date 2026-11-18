import threading
import time
import unittest
from unittest.mock import patch

from bitvavo_market import _BitvavoBooks, _bitvavo_catalog, run_bitvavo


NOW = 1_795_038_150.0


def market(symbol="BTC", **changes):
    return {
        "market": f"{symbol}-EUR", "base": symbol, "quote": "EUR",
        "status": "trading", "pricePrecision": None,
        "minOrderInBaseAsset": "0.00008493", "minOrderInQuoteAsset": "5.00",
        "maxOrderInBaseAsset": "16985.41514115", "maxOrderInQuoteAsset": "1000000000.00",
        "quantityDecimals": 8, "notionalDecimals": 2, "tickSize": "1.00",
        "maxOpenOrders": 400, "feeCategory": "A",
        "orderTypes": ["market", "limit", "stopLoss", "stopLossLimit", "takeProfit", "takeProfitLimit"],
        **changes,
    }


def depth_one(symbol="BTC", **changes):
    return {
        "market": f"{symbol}-EUR", "nonce": 462006125,
        "bids": [["57008", "0.23226147"]], "asks": [["57009", "0.0314545"]],
        "timestamp": 1_795_038_149_750_000_000, **changes,
    }


class BitvavoMarketTests(unittest.TestCase):
    def setUp(self):
        self.state = _BitvavoBooks()
        self.state.replace(_bitvavo_catalog([market()]))

    def test_native_eur_market_and_current_quantity_rules(self):
        rows = _bitvavo_catalog([
            market(), market("ADA"), market("SOL", quote="USDC", market="SOL-USDC"),
            market("ETH", market="ETH-EURC"), market("XRP", quantityDecimals=6),
        ])
        self.assertEqual(set(rows), {"BTC", "ADA", "XRP"})
        self.assertEqual(rows["XRP"]["step"], 0.000001)
        self.assertEqual((rows["BTC"]["min_base"], rows["BTC"]["min_quote"]), (0.00008493, 5))
        self.assertFalse(rows["ADA"]["eligible"])
        self.assertEqual(rows["ADA"]["source"], "price_indication")

    def test_invalid_filters_and_market_restrictions_prevent_execution(self):
        for changes in (
            {"status": "auction"}, {"status": "halted"}, {"status": "cancelOnly"},
            {"orderTypes": ["limit"]}, {"quantityDecimals": True},
            {"minOrderInBaseAsset": "0"}, {"minOrderInQuoteAsset": "NaN"},
        ):
            with self.subTest(changes=changes):
                self.state.replace(_bitvavo_catalog([market(**changes)]))
                self.state.update("BTC", depth_one(), NOW - 0.5, NOW)
                self.assertFalse(self.state.quotes())

    def test_quote_uses_exchange_snapshot_time_and_actual_top_sizes(self):
        self.state.update("BTC", depth_one(), NOW - 0.5, NOW)
        quote = self.state.quotes()["BTC"]
        self.assertEqual((quote["bid"], quote["ask"]), (57008, 57009))
        self.assertEqual((quote["bid_size"], quote["ask_size"]), (0.23226147, 0.0314545))
        self.assertEqual((quote["ts"], quote["source_ts"], quote["received_at"]), (NOW - 0.25, NOW - 0.25, NOW))
        self.assertEqual(quote["step"], 0.00000001)

    def test_stale_future_crossed_empty_and_wrong_market_snapshots_are_rejected(self):
        for changes in (
            {"timestamp": 1_795_038_140_750_000_000},
            {"timestamp": 1_795_038_152_750_000_000},
            {"timestamp": 1_795_038_148_250_000_000},
            {"timestamp": 1_795_038_149_750}, {"timestamp": None},
            {"market": "ETH-EUR"}, {"asks": []}, {"bids": [["57008", "0"]]},
            {"asks": [["57007", "0.04"]]}, {"nonce": -1},
        ):
            with self.subTest(changes=changes):
                state = _BitvavoBooks()
                state.replace(_bitvavo_catalog([market()]))
                state.update("BTC", depth_one(**changes), NOW - 0.5, NOW)
                self.assertFalse(state.quotes())

    def test_duplicate_timestamp_or_lower_nonce_cannot_refresh_a_quote(self):
        self.state.update("BTC", depth_one(), NOW - 0.5, NOW)
        self.state.update("BTC", depth_one(), NOW, NOW + 0.1)
        self.assertFalse(self.state.quotes())
        self.state.update("BTC", depth_one(nonce=462006124, timestamp=1_795_038_150_200_000_000), NOW, NOW + 0.3)
        self.assertFalse(self.state.quotes())
        self.state.update("BTC", depth_one(timestamp=1_795_038_150_250_000_000), NOW, NOW + 0.4)
        self.assertEqual(self.state.quotes()["BTC"]["source_ts"], NOW + 0.25)

    def test_market_metadata_change_invalidates_existing_book(self):
        self.state.update("BTC", depth_one(), NOW - 0.5, NOW)
        self.state.replace(_bitvavo_catalog([market(status="halted")]))
        self.assertFalse(self.state.quotes())
        self.assertFalse(self.state.catalog()["BTC"]["observable"])

    def test_poll_publishes_quote_and_fallback_indications_for_all_observed_pairs(self):
        stop = threading.Event()
        result = []

        def api_response(url):
            received = time.time()
            if url.endswith("/markets"):
                return [market(), market("ETH"), market("ADA")], received
            if url.endswith("/ticker/book"):
                return [{"market": f"{symbol}-EUR", "bid": "7", "ask": "8", "bidSize": "5", "askSize": "5"}
                        for symbol in ("BTC", "ETH", "ADA")], received
            if url.endswith("/BTC-EUR/book?depth=1"):
                return depth_one(timestamp=time.time_ns()), received
            if url.endswith("/ETH-EUR/book?depth=1"):
                raise TimeoutError("Test depth endpoint timeout")
            raise AssertionError(f"Unexpected request for {url}")

        def publish(quotes, status, catalog, indications):
            if not catalog:
                return
            result.append((quotes, catalog, indications))
            stop.set()

        with patch("bitvavo_market._get_json", side_effect=api_response):
            run_bitvavo(stop, publish)
        quotes, catalog, indications = result[-1]
        self.assertEqual(set(quotes), {"BTC"})
        self.assertEqual(set(indications), {"ADA", "BTC", "ETH"})
        self.assertTrue(catalog["ETH"]["eligible"])
        self.assertTrue(catalog["ETH"]["observable"])
        self.assertIsNone(indications["ETH"]["source_ts"])
