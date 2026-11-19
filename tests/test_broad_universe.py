"""Broad market selection converts USDT/USDC volumes to EUR without hiding risk."""
import unittest

from broad_universe import allocate, build_snapshot


def pair(base, quote, status="TRADING"):
    return {"symbol": f"{base}{quote}", "baseAsset": base, "quoteAsset": quote,
            "status": status, "isSpotTradingAllowed": True}


class BroadUniverseTests(unittest.TestCase):
    def test_quotes_are_converted_and_risky_markets_are_excluded(self):
        info = {"symbols": [
            pair("BTC", "EUR"), pair("ETH", "USDT"), pair("SOL", "USDC"),
            pair("USDC", "USDT"), pair("HYPE", "USDT"), pair("OLD", "EUR", "BREAK"),
            pair("BTC", "TRY"),
        ]}
        tickers = [
            {"symbol": "EURUSDT", "lastPrice": "1.25", "quoteVolume": "10000000"},
            {"symbol": "USDCUSDT", "lastPrice": "1.0", "quoteVolume": "10000000"},
            {"symbol": "BTCEUR", "lastPrice": "50000", "quoteVolume": "5000000"},
            {"symbol": "ETHUSDT", "lastPrice": "2500", "quoteVolume": "4000000"},
            {"symbol": "SOLUSDC", "lastPrice": "100", "quoteVolume": "3000000"},
            {"symbol": "USDCUSDT", "lastPrice": "1", "quoteVolume": "9000000"},
            {"symbol": "HYPEUSDT", "lastPrice": "30", "quoteVolume": "100"},
            {"symbol": "OLDEUR", "lastPrice": "1", "quoteVolume": "9000000"},
        ]
        payload = build_snapshot(info, tickers, now=1000)
        markets = {row["pair"]: row for row in payload["markets"]}
        self.assertIn("BTCEUR", markets)
        self.assertEqual(markets["BTCEUR"]["execution"], "native_eur")
        self.assertAlmostEqual(markets["ETHUSDT"]["price_eur"], 2000.0)
        self.assertEqual(markets["ETHUSDT"]["execution"], "conversion_required")
        self.assertFalse(markets["ETHUSDT"]["paper_eligible"])
        self.assertNotIn("USDCUSDT", markets)
        self.assertNotIn("HYPEUSDT", markets)
        self.assertNotIn("OLDEUR", markets)
        self.assertEqual(payload["summary"]["by_quote"]["EUR"], 1)

    def test_allocation_splits_budget_and_flags_simulated_quotes(self):
        payload = {"markets": [
            {"symbol": "BTC", "pair": "BTCEUR", "quote": "EUR", "score": 100,
             "execution": "native_eur", "paper_eligible": True},
            {"symbol": "ETH", "pair": "ETHUSDT", "quote": "USDT", "score": 50,
             "execution": "conversion_required", "paper_eligible": False},
        ]}
        result = allocate(payload, 1000, max_markets=2, max_share=0.4)
        self.assertEqual(result["deployed_eur"], 733.33)
        self.assertEqual({row["symbol"] for row in result["allocations"]}, {"BTC", "ETH"})
        paper = allocate(payload, 1000, max_markets=2, max_share=0.8, paper_only=True)
        self.assertEqual([row["symbol"] for row in paper["allocations"]], ["BTC"])

    def test_without_eurusdt_no_usdt_market_is_selected(self):
        info = {"symbols": [pair("BTC", "EUR"), pair("ETH", "USDT")]}
        tickers = [{"symbol": "BTCEUR", "lastPrice": "50000", "quoteVolume": "5000000"},
                   {"symbol": "ETHUSDT", "lastPrice": "2500", "quoteVolume": "4000000"}]
        payload = build_snapshot(info, tickers, now=1000)
        self.assertEqual([row["pair"] for row in payload["markets"]], ["BTCEUR"])


if __name__ == "__main__":
    unittest.main()
