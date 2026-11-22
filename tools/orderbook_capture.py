"""Capture timestamped public top-of-book snapshots for both carry legs."""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from maker_execution import snapshot_path  # noqa: E402

SPOT = "https://data-api.binance.vision/api/v3/ticker/bookTicker"
PERP = "https://fapi.binance.com/fapi/v1/ticker/bookTicker"
MAX_BYTES = 16_384


def fetch_book(url, *, timeout=15):
    request = Request(url, headers={"User-Agent": "Spreadwerk-Research/1.0",
                                    "Accept": "application/json"})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read(MAX_BYTES + 1))


def snapshot_from_payload(payload, *, symbol, market, ts=None):
    try:
        row = {
            "ts": int(ts if ts is not None else time.time() * 1000),
            "symbol": symbol, "market": market,
            "bid": float(payload["bidPrice"]), "ask": float(payload["askPrice"]),
            "bid_size": float(payload["bidQty"]), "ask_size": float(payload["askQty"]),
        }
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if min(row["bid"], row["ask"], row["bid_size"], row["ask_size"]) <= 0:
        return None
    return row if row["ask"] >= row["bid"] else None


def capture(data_dir, *, symbols, markets=("spot", "perp"), seconds=60,
            interval=2.0, fetch=fetch_book, now=time.time):
    """Poll both public books and append one JSONL row per observation."""
    data_dir = Path(data_dir)
    paths = {(symbol, market): snapshot_path(data_dir, symbol, market)
             for symbol in symbols for market in markets}
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)
    written = {key: 0 for key in paths}
    deadline = now() + max(0.0, seconds)
    while now() < deadline:
        for symbol in symbols:
            for market in markets:
                url = f"{(SPOT if market == 'spot' else PERP)}?symbol={symbol}"
                try:
                    row = snapshot_from_payload(fetch(url), symbol=symbol,
                                                market=market)
                except (OSError, ValueError, KeyError):
                    continue
                if not row:
                    continue
                with paths[(symbol, market)].open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row, separators=(",", ":")) + "\n")
                written[(symbol, market)] += 1
        time.sleep(max(0.25, interval))
    return {
        "status": "complete" if any(written.values()) else "unavailable",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "symbols": list(symbols), "markets": list(markets),
        "written": {f"{symbol}-{market}": count
                    for (symbol, market), count in written.items()},
        "total": sum(written.values()),
    }


def main():
    parser = argparse.ArgumentParser(description="Binance Top-of-Book-Snapshots")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,BNBUSDT")
    parser.add_argument("--markets", default="spot,perp")
    parser.add_argument("--seconds", type=float, default=90)
    parser.add_argument("--interval", type=float, default=2.0)
    args = parser.parse_args()
    result = capture(
        args.data_dir,
        symbols=tuple(item.strip().upper() for item in args.symbols.split(",") if item.strip()),
        markets=tuple(item.strip().lower() for item in args.markets.split(",") if item.strip()),
        seconds=args.seconds, interval=args.interval,
    )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()