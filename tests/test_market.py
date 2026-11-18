import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from market import (
    MarketFeed,
    _bitstamp_catalog,
    _coinbase_catalog,
    _CoinbaseBooks,
    _indication_catalog,
    _indication_rows,
    _KrakenQuotes,
)

NOW = 1_795_038_150.0


def timestamp(seconds):
    return datetime.fromtimestamp(seconds, UTC).isoformat()


def kraken_message(channel, data, kind="update"):
    return {"channel": channel, "data": data, "type": kind}


class CoinbaseTests(unittest.TestCase):
    def setUp(self):
        self.product = {
            "id": "BTC-EUR",
            "base_currency": "BTC",
            "quote_currency": "EUR",
            "base_increment": "0.00000001",
            "min_market_funds": "0.84",
            "status": "online",
        }
        self.state = _CoinbaseBooks()
        self.state.replace(_coinbase_catalog([self.product]))
        self.book = {
            "type": "snapshot",
            "product_id": "BTC-EUR",
            "bids": [["55000.12", "0.008"], ["55000.11", "0.001"]],
            "asks": [["55000.40", "0.01"]],
        }
        self.update = {
            "type": "l2update",
            "product_id": "BTC-EUR",
            "changes": [["sell", "55000.40", "0.01"]],
            "time": timestamp(NOW - 0.25),
        }

    def test_native_eur_order_book_uses_price_and_aggregate_quantity(self):
        self.state.update(self.update, NOW)
        self.assertEqual(self.state.books, {})
        self.state.update(self.book, NOW)
        self.assertEqual(self.state.books, {})
        self.state.update(self.update, NOW)
        quote = self.state.books["BTC"]
        self.assertEqual(quote["venue"], "Coinbase")
        self.assertEqual(quote["symbol"], "BTC")
        self.assertEqual((quote["bid"], quote["ask"]), (55000.12, 55000.40))
        self.assertEqual((quote["bid_size"], quote["ask_size"]), (0.008, 0.01))
        self.assertEqual((quote["min_base"], quote["min_quote"], quote["step"]), (1e-8, 0.84, 1e-8))
        self.assertEqual(quote["ts"], NOW - 0.25)
        self.assertEqual(quote["received_at"], NOW)

    def test_stale_crossed_and_empty_data_cannot_be_quotes(self):
        cases = (
            {"time": timestamp(NOW - 20)},
            {"time": timestamp(NOW + 20)},
            {"changes": [["sell", "1", "1"]]},
            {"changes": [["sell", "55000.40", "0"]]},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                self.state.update(self.book, NOW)
                self.state.update({**self.update, **overrides}, NOW)
                self.assertEqual(self.state.books, {})

    def test_zero_quantity_removes_price_level_and_out_of_order_requires_resync(self):
        self.state.update(self.book, NOW)
        self.state.update({**self.update, "changes": [["buy", "55000.12", "0"]]}, NOW)
        self.assertEqual(self.state.books["BTC"]["bid"], 55000.11)
        with self.assertRaises(ValueError):
            self.state.update({**self.update, "time": timestamp(NOW - 1)}, NOW)

    def test_restricted_market_clears_previously_current_prices(self):
        self.state.update(self.book, NOW)
        self.state.update(self.update, NOW)
        self.state.replace(_coinbase_catalog([{**self.product, "auction_mode": True}]))
        self.assertEqual(self.state.books, {})
        self.state.replace(_coinbase_catalog([self.product]))
        self.state.update(self.update, NOW)
        self.assertEqual(self.state.books, {})

    def test_an_additional_native_eur_market_is_discovered(self):
        listed = {**self.product, "id": "ADA-EUR", "base_currency": "ADA"}
        self.assertTrue(_coinbase_catalog([listed])["ADA"]["eligible"])

    def test_products_require_online_native_eur_and_order_constraints(self):
        self.assertEqual(_coinbase_catalog([{**self.product, "quote_currency": "USD"}]), {})
        for overrides in (
            {"status": "offline"},
            {"limit_only": True},
            {"base_increment": "0"},
            {"min_market_funds": "inf"},
        ):
            with self.subTest(overrides=overrides):
                self.assertFalse(_coinbase_catalog([{**self.product, **overrides}])["BTC"]["eligible"])


class KrakenTests(unittest.TestCase):
    def setUp(self):
        self.state = _KrakenQuotes()
        self.instrument = {
            "symbol": "BTC/EUR",
            "base": "BTC",
            "quote": "EUR",
            "status": "online",
            "qty_min": 0.00006,
            "qty_increment": 0.00000001,
            "cost_min": 0.45,
        }
        self.ticker = {
            "symbol": "BTC/EUR",
            "bid": 55000.1,
            "ask": 55000.2,
            "bid_qty": 0.0081,
            "ask_qty": 0.0102,
            "timestamp": timestamp(NOW - 0.25),
        }

    def update_status(self, status):
        self.state.update(kraken_message("status", [{"system": status}]), NOW)

    def update_instrument(self, **changes):
        self.state.update(kraken_message("instrument", {"pairs": [{**self.instrument, **changes}]}), NOW)

    def update_ticker(self, **changes):
        self.state.update(kraken_message("ticker", [{**self.ticker, **changes}]), NOW)

    def test_quote_requires_online_exchange_and_instrument_metadata(self):
        self.update_status("online")
        self.update_ticker()
        self.assertEqual(self.state.quotes(), {})
        self.update_instrument()
        quote = self.state.quotes()["BTC"]
        self.assertEqual((quote["venue"], quote["symbol"]), ("Kraken", "BTC"))
        self.assertEqual((quote["bid_size"], quote["ask_size"]), (0.0081, 0.0102))
        self.assertEqual((quote["min_base"], quote["min_quote"], quote["step"]), (0.00006, 0.45, 1e-8))
        self.update_instrument(status="cancel_only")
        self.assertEqual(self.state.quotes(), {})

    def test_instrument_snapshot_discovers_all_native_eur_and_purges_removed_markets(self):
        self.update_status("online")
        ada = {**self.instrument, "symbol": "ADA/EUR", "base": "ADA"}
        self.state.update(kraken_message("instrument", {"pairs": [ada]}, "snapshot"), NOW)
        self.update_ticker(symbol="ADA/EUR")
        self.assertIn("ADA", self.state.quotes())
        self.state.update(kraken_message("instrument", {"pairs": []}, "snapshot"), NOW)
        self.update_ticker(symbol="ADA/EUR")
        self.assertEqual(self.state.quotes(), {})

    def test_delayed_event_cannot_overwrite_newer_data_or_survive_restriction(self):
        self.update_status("online")
        self.update_instrument()
        self.update_ticker()
        self.update_ticker(bid=54990.0, timestamp=timestamp(NOW - 1.5))
        self.assertEqual(self.state.quotes()["BTC"]["bid"], 55000.1)
        self.update_status("maintenance")
        self.update_status("online")
        self.assertEqual(self.state.quotes(), {})

    def test_ticks_during_pair_restriction_do_not_become_fills_after_reopening(self):
        self.update_status("online")
        self.update_instrument(status="cancel_only")
        self.update_ticker()
        self.update_instrument()
        self.assertEqual(self.state.quotes(), {})
        self.update_ticker()
        self.assertIn("BTC", self.state.quotes())


class MarketFeedTests(unittest.TestCase):
    def test_discovery_observation_is_separate_from_a_timestamped_quote(self):
        feed = MarketFeed()
        feed._catalog["Bitvavo"]["BTC"] = {
            "venue": "Bitvavo", "symbol": "BTC", "eligible": False,
            "subscribed": False, "observable": True,
        }
        feed._indications["Bitvavo"]["BTC"] = {"symbol": "BTC", "received_at": NOW}
        with patch("market.time.time", return_value=NOW):
            frame = feed.snapshot()
        self.assertEqual(frame["quotes"], [])
        self.assertEqual(frame["indications"][0]["symbol"], "BTC")
        self.assertEqual(frame["coverage"]["Bitvavo"]["observable"], 1)
        self.assertEqual(frame["coverage"]["Bitvavo"]["fresh"], 0)

    def test_snapshot_expires_old_exchange_time_and_returns_a_copy(self):
        feed = MarketFeed()
        feed._quotes["Coinbase"]["BTC"] = {"symbol": "BTC", "ts": NOW - 3, "received_at": NOW}
        with patch("market.time.time", return_value=NOW):
            snapshot = feed.snapshot()
            self.assertEqual(snapshot["quotes"][0]["symbol"], "BTC")
            snapshot["quotes"][0]["symbol"] = "modified copy"
            self.assertEqual(feed.snapshot()["quotes"][0]["symbol"], "BTC")
        with patch("market.time.time", return_value=NOW + 2):
            self.assertEqual(feed.snapshot()["quotes"], [])

    def test_bitstamp_no_matching_halt_is_observed_as_restricted(self):
        product = {
            "base_currency": "ADA", "counter_currency": "EUR", "market_symbol": "adaeur",
            "market_type": "SPOT", "trading": "Enabled", "matching": "Disabled",
            "instant_and_market_orders": "Enabled", "base_decimals": 8, "minimum_order_value": "10",
        }
        listing = _bitstamp_catalog([product])["ADA"]
        self.assertFalse(listing["eligible"])
        self.assertEqual(listing["status"], "matching_restricted")
        active = _bitstamp_catalog([{**product, "matching": "Enabled"}])["ADA"]
        self.assertTrue(active["eligible"])
        self.assertEqual((active["min_quote"], active["step"]), (10, 1e-8))

    def test_ticker_without_exchange_timestamp_is_an_indication(self):
        product = {"market": "ADA-EUR", "base": "ADA", "quote": "EUR", "status": "trading"}
        listings = _indication_catalog("Bitvavo", [product])
        data = {"market": "ADA-EUR", "bid": ".20", "ask": ".22", "bidSize": "12", "askSize": "14"}
        rows = _indication_rows("Bitvavo", listings, ("market", "bid", "ask", "bidSize", "askSize"), [data], NOW)
        self.assertEqual(rows["ADA"]["received_at"], NOW)
        self.assertIsNone(rows["ADA"]["source_ts"])
        self.assertNotIn("ts", rows["ADA"])
        self.assertFalse(listings["ADA"]["eligible"])


if __name__ == "__main__":
    unittest.main()
