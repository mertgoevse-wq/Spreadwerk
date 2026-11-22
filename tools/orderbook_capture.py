"""Capture timestamped public top-of-book snapshots for both carry legs."""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from maker_execution import snapshot_path  # noqa: E402

SPOT = "https://api.binance.com/api/v3/ticker/bookTicker"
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


def _skew_summary(samples):
    if not samples:
        return {"pairs": 0, "median_ms": None, "p95_ms": None, "max_ms": None}
    ordered = sorted(samples)
    p95 = ordered[min(len(ordered) - 1, max(0, int(len(ordered) * 0.95) - 1))]
    return {
        "pairs": len(ordered),
        "median_ms": round(ordered[len(ordered) // 2], 1),
        "p95_ms": round(p95, 1),
        "max_ms": round(ordered[-1], 1),
    }


def capture(data_dir, *, symbols, markets=("spot", "perp"), seconds=60,
            interval=2.0, fetch=fetch_book, now=time.time):
    """Poll both public books together and append paired JSONL observations.

    A pair is written only when every requested leg succeeded.  The shared
    ``pair_ts`` is the later local receive time; ``skew_ms`` is the measured
    difference.  This is the closest a public REST poll can get to one moment;
    it is not an exchange sequence or an atomic snapshot.
    """
    data_dir = Path(data_dir)
    markets = tuple(markets)
    paths = {(symbol, market): snapshot_path(data_dir, symbol, market)
             for symbol in symbols for market in markets}
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)
    written = {key: 0 for key in paths}
    failures = 0
    skew_samples, start = [], now()
    pair_index = 0
    deadline = start + max(0.0, seconds)
    workers = max(2, len(markets))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while now() < deadline:
            for symbol in symbols:
                def fetch_leg(market):
                    url = f"{(SPOT if market == 'spot' else PERP)}?symbol={symbol}"
                    sent_ts = int(now() * 1000)
                    payload = fetch(url)
                    return market, sent_ts, int(now() * 1000), payload

                results = {}
                try:
                    for market, sent_ts, recv_ts, payload in pool.map(fetch_leg, markets):
                        row = snapshot_from_payload(payload, symbol=symbol,
                                                    market=market, ts=recv_ts)
                        if row:
                            row["leg_ts"] = recv_ts
                            row["leg_sent_ts"] = sent_ts
                            results[market] = row
                except (OSError, ValueError, KeyError, TypeError):
                    failures += 1
                    continue
                if len(results) != len(markets):
                    failures += 1
                    continue
                pair_index += 1
                pair_ts = max(row["ts"] for row in results.values())
                skew = pair_ts - min(row["ts"] for row in results.values())
                pair_id = f"{int(start * 1000)}-{pair_index}"
                for market, row in results.items():
                    row.update(pair_id=pair_id, pair_ts=pair_ts, skew_ms=skew)
                    with paths[(symbol, market)].open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(row, separators=(",", ":")) + "\n")
                    written[(symbol, market)] += 1
                skew_samples.append(skew)
            time.sleep(max(0.25, interval))
    return {
        "status": "complete" if any(written.values()) else "unavailable",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "symbols": list(symbols), "markets": list(markets),
        "written": {f"{symbol}-{market}": count
                    for (symbol, market), count in written.items()},
        "total": sum(written.values()),
        "pairs": pair_index,
        "failures": failures,
        "skew": _skew_summary(skew_samples),
        "note": ("Both legs are fetched concurrently in one poll. Timestamps are "
                 "local send/receive times, not an exchange match sequence. The "
                 "spot leg uses api.binance.com because the public data-api mirror "
                 "was measured about 850 ms slower and would dominate the skew."),
    }


def prune_snapshots(data_dir, *, symbols, markets=("spot", "perp"), keep_days=30,
                    now=time.time):
    """Drop rows older than ``keep_days`` so a continuous recorder stays bounded."""
    cutoff = int((now() - max(0.0, keep_days) * 86_400) * 1000)
    removed = {}
    for symbol in symbols:
        for market in markets:
            path = snapshot_path(data_dir, symbol, market)
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            kept = []
            for line in lines:
                try:
                    row = json.loads(line)
                    timestamp = int(row.get("ts"))
                except (ValueError, TypeError, AttributeError):
                    continue
                if timestamp >= cutoff:
                    kept.append(line)
            if len(kept) != len(lines):
                pending = path.with_suffix(".tmp")
                pending.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
                pending.replace(path)
            removed[f"{symbol}-{market}"] = len(lines) - len(kept)
    return removed


def main():
    parser = argparse.ArgumentParser(description="Binance Top-of-Book-Snapshots")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,BNBUSDT")
    parser.add_argument("--markets", default="spot,perp")
    parser.add_argument("--seconds", type=float, default=90)
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--hours", type=float, default=0,
                        help="Stunden kontinuierlich aufzeichnen (0 = einmaliger Lauf)")
    parser.add_argument("--keep-days", type=float, default=30,
                        help="Aufbewahrung in Tagen; ältere Zeilen werden verworfen")
    args = parser.parse_args()
    symbols = tuple(item.strip().upper() for item in args.symbols.split(",") if item.strip())
    markets = tuple(item.strip().lower() for item in args.markets.split(",") if item.strip())
    deadline = time.time() + max(0.0, args.hours) * 3600
    while True:
        remaining = deadline - time.time()
        result = capture(
            args.data_dir, symbols=symbols, markets=markets,
            seconds=args.seconds if args.hours <= 0 else max(0.0, min(args.seconds, remaining)),
            interval=args.interval,
        )
        result["pruned"] = prune_snapshots(
            args.data_dir, symbols=symbols, markets=markets, keep_days=args.keep_days,
        )
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if args.hours <= 0 or time.time() >= deadline:
            break


if __name__ == "__main__":
    main()