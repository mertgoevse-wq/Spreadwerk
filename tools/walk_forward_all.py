"""Walk-forward over the whole broad universe with identical costs.

  python tools/walk_forward_all.py --limit 12 --folds 3
  python tools/walk_forward_all.py --dry-run

Reads the cached broad-universe snapshot, fetches daily public bars per market
and runs :mod:`walk_forward` for every available strategy family. The report is
written to the ignored ``data/walk_forward_report.json``. Nothing here places an
order or promotes a strategy into the live gate.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import model_data  # noqa: E402
import walk_forward  # noqa: E402

SNAPSHOT = ROOT / "data" / "broad-universe.json"
REPORT = ROOT / "data" / "walk_forward_report.json"
MIN_BARS = 320


def load_markets(limit, quotes):
    payload = json.loads(SNAPSHOT.read_text(encoding="utf-8"))["payload"]
    markets = payload.get("markets") or []
    wanted = [row for row in markets if row.get("quote") in quotes]
    return wanted[:limit] if limit else wanted


def _unix(day):
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def fetch_bars(pair, days):
    # venue_daily_bars speaks unix seconds, not date objects.
    end = date.today() - timedelta(days=1)
    start = end - timedelta(days=days)
    return model_data.venue_daily_bars("Binance", pair, _unix(start), _unix(end))


def load_series(row, days):
    """Direct pair first, then the same asset as an EUR pair.

    Binance klines currently return nothing from this host, and the other venue
    adapters are hard-wired to EUR pairs. The proxy is labelled in the report so
    a USDT/USDC result is never presented as a USDT/USDC backtest.
    """
    pair = row.get("pair") or f"{row.get('symbol')}{row.get('quote')}"
    symbol, quote = row.get("symbol"), row.get("quote")
    bars = fetch_bars(pair, days)
    if len(bars) >= MIN_BARS:
        return bars, "direct"
    if quote != "EUR" and isinstance(symbol, str) and symbol:
        end = date.today() - timedelta(days=1)
        start = end - timedelta(days=days)
        bars = model_data.venue_daily_bars("Bitvavo", f"{symbol}EUR", _unix(start), _unix(end))
        if len(bars) >= MIN_BARS:
            return bars, f"{symbol}/EUR proxy"
    return bars, "insufficient"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument("--days", type=int, default=900)
    parser.add_argument("--folds", type=int, default=3)
    parser.add_argument("--quotes", nargs="*", default=["EUR", "USDT", "USDC"])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    markets = load_markets(args.limit, set(args.quotes))
    print(f"{len(markets)} Märkte, {args.folds} Faltungen, Zeitraum {args.days} Tage")
    if args.dry_run:
        print(json.dumps(markets[:5], ensure_ascii=False, indent=2))
        return 0
    report, failures = [], []
    for row in markets:
        pair = row.get("pair") or f"{row.get('symbol')}{row.get('quote')}"
        try:
            bars, basis = load_series(row, args.days)
        except Exception as exc:  # noqa: BLE001 - public endpoints fail per market
            failures.append({"pair": pair, "stage": "fetch", "error": f"{type(exc).__name__}: {exc}"[:200]})
            continue
        if len(bars) < MIN_BARS:
            failures.append({"pair": pair, "stage": "bars", "error": f"nur {len(bars)} Kerzen"})
            continue
        try:
            result = walk_forward.evaluate_market(pair, bars, folds=args.folds)
        except Exception as exc:  # noqa: BLE001 - one market must not stop the run
            failures.append({"pair": pair, "stage": "evaluate", "error": f"{type(exc).__name__}: {exc}"[:200]})
            continue
        result["quote"] = row.get("quote")
        result["basis"] = basis
        report.append(result)
        print(f"{pair:14s} bars={result['bars']:4d} basis={basis:16s} qualified={result['qualified']}")
    summary = {
        "markets": len(report), "failures": len(failures),
        "qualified_markets": sum(1 for row in report if row["qualified"]),
        "paper_only": True, "orders": 0,
        "report": report, "failure_details": failures,
    }
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: summary[key] for key in
                      ("markets", "failures", "qualified_markets", "paper_only", "orders")},
                     ensure_ascii=False))
    print(f"Bericht: {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
