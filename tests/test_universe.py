from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from universe import STABLES, Universe


def quote(venue, symbol, bid, ask, size=10.0):
    return {"venue": venue, "symbol": symbol, "bid": bid, "ask": ask,
            "bid_size": size, "ask_size": size, "ts": 100.0}


def listing(venue, symbol, min_quote=5.0):
    return {"venue": venue, "symbol": symbol, "pair": f"{symbol}-EUR", "eligible": True,
            "source": "order_book", "rules": {"min_quote": min_quote}}


class UniverseTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.universe = Universe(Path(folder.name))
        self.frame = {
            "quotes": [
                quote("Kraken", "BTC", 50_000, 50_050),
                quote("Coinbase", "BTC", 50_100, 50_150),
                quote("Kraken", "ETH", 2_000, 2_010),
                quote("Kraken", "USDT", 1.0, 1.0002),
                quote("Coinbase", "USDT", 1.0001, 1.0003),
            ],
            "catalog": [
                listing("Kraken", "BTC"), listing("Coinbase", "BTC"),
                listing("Kraken", "ETH"), listing("Kraken", "USDT"),
                listing("Coinbase", "USDT"), listing("Kraken", "SOL"),
            ],
            "venues": {"Kraken": "Live (5/6)", "Coinbase": "Live (2/2)"},
        }

    def test_coverage_research_and_tradeable_are_separate(self):
        snapshot = self.universe.snapshot(self.frame, force=True)
        summary = snapshot["summary"]
        self.assertEqual(summary["symbols"], 3)
        self.assertEqual(summary["active_markets"], 3)
        self.assertEqual(summary["research_eligible"], 3)
        self.assertEqual(summary["paper_tradeable"], 1)  # BTC only; stable excluded
        self.assertEqual(summary["venues_live"], 2)
        self.assertTrue(0 < summary["data_quality_pct"] <= 100)
        top = {item["symbol"]: item for item in snapshot["top"]}
        self.assertEqual(top["BTC"]["venue_count"], 2)
        self.assertTrue(top["BTC"]["paper_tradeable"])
        self.assertFalse(top["USDT"]["paper_tradeable"])
        self.assertTrue((self.universe.path).exists())

    def test_new_and_delisted_listings_are_reported(self):
        self.universe.snapshot(self.frame, force=True)
        changed = dict(self.frame)
        changed["quotes"] = [quote("Kraken", "SOL", 100, 101)]
        changed["catalog"] = [listing("Kraken", "SOL")]
        snapshot = self.universe.snapshot(changed, force=True)
        summary = snapshot["summary"]
        self.assertIn("Kraken:SOL", summary["new_listings"])
        self.assertIn("Kraken:BTC", summary["delisted"])
        self.assertEqual(summary["symbols"], 1)

    def test_expanded_stables_including_usds_are_excluded_from_tradeable(self):
        required = {
            "USDT", "USDC", "DAI", "TUSD", "FDUSD", "EURC", "PYUSD",
            "USDS", "USDE", "USDG", "USDQ", "RLUSD", "USDP", "GUSD",
            "FRAX", "LUSD", "CRVUSD", "GHO", "EURT", "EURI", "AEUR",
            "EURS", "EUROC", "UST", "USTC",
        }
        self.assertTrue(required <= STABLES)
        frame = {
            "quotes": [
                quote("Kraken", "USDS", 0.92, 0.9205),
                quote("Coinbase", "USDS", 0.9201, 0.9206),
            ],
            "catalog": [listing("Kraken", "USDS"), listing("Coinbase", "USDS")],
            "venues": {"Kraken": "Live", "Coinbase": "Live"},
        }
        snapshot = self.universe.snapshot(frame, force=True)
        self.assertEqual(snapshot["summary"]["paper_tradeable"], 0)
        self.assertFalse(snapshot["top"][0]["paper_tradeable"])
