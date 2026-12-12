"""Offline demo feed for ``app.py --demo``.

The demo shows a funded, empty paper account.  Prices are synthetic and
deterministic; the feed never opens a socket and never writes into a real
ledger.  A demo frame is labelled ``Demo`` on every venue so nobody mistakes it
for a live quote.
"""
from __future__ import annotations

import math
import time

DEMO_MARKETS = (
    ("Kraken", "BTC", 94_000.0, 6.0),
    ("Coinbase", "BTC", 94_060.0, 7.0),
    ("Kraken", "ETH", 3_100.0, 8.0),
    ("Coinbase", "ETH", 3_104.0, 9.0),
    ("Bitstamp", "SOL", 178.0, 10.0),
    ("Kraken", "XRP", 2.05, 12.0),
)


def demo_quotes(now=None) -> list[dict]:
    """Build a two-sided quote set around a slow sine wave."""
    moment = time.time() if now is None else float(now)
    quotes = []
    for index, (venue, symbol, base, spread_bps) in enumerate(DEMO_MARKETS):
        wave = math.sin(moment / 90.0 + index) * 0.004
        mid = base * (1 + wave)
        half = mid * spread_bps / 20_000.0
        quotes.append({
            "venue": venue, "symbol": symbol,
            "bid": round(mid - half, 8), "ask": round(mid + half, 8),
            "bid_size": 1.0, "ask_size": 1.0,
            "ts": moment, "source_ts": moment,
            "step": 0.00001, "min_base": 0.00001, "min_quote": 5.0,
        })
    return quotes


class DemoFeed:
    """Drop-in replacement for ``MarketFeed`` that never uses the network."""

    demo = True

    def __init__(self):
        self._started = False
        self.started_at = None

    def start(self):
        self._started = True
        self.started_at = time.time()

    def stop(self):
        self._started = False

    def snapshot(self) -> dict:
        quotes = demo_quotes() if self._started else []
        venues = {}
        for venue, symbol, _, _ in DEMO_MARKETS:
            venues[venue] = "Demo"
        return {
            "quotes": quotes,
            "venues": venues,
            "catalog": [],
            "indications": [],
            "coverage": {},
            "source": "demo",
            "demo": True,
        }
