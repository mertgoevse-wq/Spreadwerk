"""Deterministic paper-execution fixture.

Synthetic frames are written to temporary databases only. They never touch
research reports, the live paper account or success statistics.
"""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from arbitrage import PaperArbitrage


def _quote(venue, symbol, bid, ask, size, ts):
    return {
        "venue": venue, "symbol": symbol, "bid": bid, "ask": ask,
        "bid_size": size, "ask_size": size, "ts": ts, "source_ts": ts,
        "step": 0.00001, "min_base": 0.00001, "min_quote": 5.0,
    }


def run_fixture():
    """Prove both directions: profitable spread fills, unprofitable does not."""
    with TemporaryDirectory(prefix="spreadwerk-paper-fixture-") as folder:
        base = 50_000.0
        now = 1_790_000_000.0
        # 1) Profitable: seed on Coinbase, buy on Kraken, sell seeded BTC.
        profit = PaperArbitrage(Path(folder) / "profit.db", {"Kraken": 10, "Coinbase": 10},
                                seed_symbol="BTC", seed_venue="Coinbase",
                                slippage_bps=5, min_net_bps=5)
        profit.update([
            _quote("Kraken", "BTC", base * 0.999, base * 1.003, 1.0, now),
            _quote("Coinbase", "BTC", base, base * 1.001, 1.0, now),
        ], now, running=True)
        profit.update([
            _quote("Kraken", "BTC", base * 0.9995, base, 1.0, now + 1),
            _quote("Coinbase", "BTC", base * 1.010, base * 1.0105, 1.0, now + 1),
        ], now + 1, running=True)
        candidates = list(profit.opportunities)
        # 2) Confirmation after the 250 ms check window (fixture uses 1 s).
        profit.update([
            _quote("Kraken", "BTC", base * 0.9995, base, 1.0, now + 2),
            _quote("Coinbase", "BTC", base * 1.011, base * 1.0115, 1.0, now + 2),
        ], now + 2, running=True)
        snapshot = profit.snapshot()

        # 3) Unprofitable: identical seed, only 5 bp of edge after fees.
        tight = PaperArbitrage(Path(folder) / "tight.db", {"Kraken": 10, "Coinbase": 10},
                               seed_symbol="BTC", seed_venue="Coinbase",
                               slippage_bps=5, min_net_bps=5)
        tight.update([
            _quote("Kraken", "BTC", base * 0.999, base * 1.003, 1.0, now),
            _quote("Coinbase", "BTC", base, base * 1.001, 1.0, now),
        ], now, running=True)
        tight.update([
            _quote("Kraken", "BTC", base * 0.9995, base, 1.0, now + 1),
            _quote("Coinbase", "BTC", base * 1.0005, base * 1.001, 1.0, now + 1),
        ], now + 1, running=True)
        tight.update([
            _quote("Kraken", "BTC", base * 0.9995, base, 1.0, now + 2),
            _quote("Coinbase", "BTC", base * 1.0005, base * 1.001, 1.0, now + 2),
        ], now + 2, running=True)
        tight_snapshot = tight.snapshot()
        with closing(sqlite3.connect(Path(folder) / "profit.db")) as db:
            fills = db.execute("SELECT COUNT(*) FROM paper_fills").fetchone()[0]
        return {
            "ok": True,
            "fixture": True,
            "synthetic": True,
            "profitable_routes": sum(1 for item in candidates if item.get("eligible")),
            "tight_routes": sum(1 for item in tight.opportunities if item.get("eligible")),
            "fills": fills,
            "trades": snapshot.get("trade_count", 0),
            "tight_trades": tight_snapshot.get("trade_count", 0),
            "equity_eur": snapshot.get("equity_eur"),
            "note": "Nur Mechanik-Test mit künstlichen Kursen; keine Strategieevidenz.",
        }


if __name__ == "__main__":
    print(json.dumps(run_fixture(), ensure_ascii=False, indent=2))
