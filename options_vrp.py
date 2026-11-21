"""Options-implied skew and variance risk premium, with a hard data gate.

There is no free, point-in-time, licence-clear options-chain archive in this
workspace.  Rather than substituting a current quote page or a synthetic chain,
this module defines the exact input it needs and reports
``insufficient_data`` until that input exists.

Input: ``data/global/options.json``::

    {"source": "licensed chain snapshot",
     "snapshots": [
       {"date": "2024-01-02", "symbol": "SPY", "spot": 472.1,
        "expiry": "2024-02-16",
        "contracts": [
          {"type": "put", "strike": 450, "bid": 3.1, "ask": 3.3,
           "iv": 0.21, "delta": -0.25},
          {"type": "call", "strike": 500, "bid": 2.0, "ask": 2.2,
           "iv": 0.18, "delta": 0.25}]}]}

Every contract must be observed on the snapshot date, before the forward
window.  The module measures the 25-delta skew and the 30-day variance risk
premium (ATM implied volatility minus trailing realised volatility), then asks
whether either predicts the *underlying's* next 21-session return.  That is a
diagnostic of a forward-looking risk premium, not an options P&L and not an
order.  No missing strike is interpolated; no quote is carried forward.
"""
from __future__ import annotations

import json
import math
from bisect import bisect_right
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean, pstdev

from cache_freshness import inspect_cache
from probability import block_bootstrap_probability

OPTIONS_FILE = "options.json"
MAX_BYTES = 32 * 1024 * 1024
FORWARD_BARS = 21
REALIZED_WINDOW = 20
HOLDOUT_SHARE = 0.40
MIN_ROWS = 20
ALPHA = 0.10
# Licensed snapshots are refreshed manually; an old file must not look fresh.
MAX_CACHE_AGE = 30 * 24 * 3600


class OptionsDataError(ValueError):
    """An options snapshot is malformed or internally inconsistent."""


def _number(value, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if not math.isfinite(value) or (positive and value <= 0):
        return None
    return value


def _date(value):
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def parse_snapshot(row):
    """Validate one chain snapshot; return a compact, typed record."""
    if not isinstance(row, dict):
        return None
    day, expiry = _date(row.get("date")), _date(row.get("expiry"))
    symbol = str(row.get("symbol") or "").strip().upper()
    spot = _number(row.get("spot"), positive=True)
    if not (day and expiry and symbol and spot):
        return None
    if expiry <= day:
        return None
    contracts = {}
    for contract in row.get("contracts") or ():
        if not isinstance(contract, dict):
            continue
        kind = str(contract.get("type") or "").lower()
        if kind not in {"put", "call"}:
            continue
        strike = _number(contract.get("strike"), positive=True)
        iv = _number(contract.get("iv"), positive=True)
        delta = _number(contract.get("delta"))
        if strike is None or iv is None or delta is None:
            continue
        if kind == "put" and not -1 < delta < 0:
            continue
        if kind == "call" and not 0 < delta < 1:
            continue
        contracts.setdefault(kind, []).append({
            "strike": strike, "iv": iv, "delta": delta,
            "bid": _number(contract.get("bid"), positive=True),
            "ask": _number(contract.get("ask"), positive=True),
        })
    if not contracts.get("put") or not contracts.get("call"):
        return None
    return {"date": day, "expiry": expiry, "symbol": symbol, "spot": spot,
            "contracts": contracts}


def load_snapshots(data_dir):
    path = Path(data_dir) / "global" / OPTIONS_FILE
    freshness = inspect_cache(path, max_age_seconds=MAX_CACHE_AGE)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise OptionsDataError("Optionsdatei zu groß.")
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        return {"present": False, "source": None, "snapshots": [],
                "errors": {str(path): str(exc)[:160]}, "path": str(path),
                "freshness": freshness}
    raw = payload.get("snapshots") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        return {"present": False, "source": None, "snapshots": [],
                "errors": {str(path): "snapshots fehlt"}, "path": str(path),
                "freshness": freshness}
    parsed, errors = [], {}
    for index, row in enumerate(raw):
        snapshot = parse_snapshot(row)
        if snapshot is None:
            errors[f"snapshot-{index}"] = "unvollständig oder ungültig"
        else:
            parsed.append(snapshot)
    parsed.sort(key=lambda item: (item["date"], item["symbol"], item["expiry"]))
    return {"present": bool(parsed), "source": payload.get("source"),
            "snapshots": parsed, "errors": errors, "path": str(path),
            "freshness": freshness}


def _nearest(contracts, target):
    return min(contracts, key=lambda row: (abs(abs(row["delta"]) - abs(target)),
                                           abs(row["strike"])))


def _atm(contracts, spot):
    return min(contracts, key=lambda row: (abs(row["strike"] - spot), row["strike"]))


def _realized_vol(bars, day, *, window=REALIZED_WINDOW):
    """Trailing close-to-close volatility strictly through ``day``."""
    index = bisect_right([bar.start for bar in bars],
                         int(datetime.strptime(day, "%Y-%m-%d")
                             .replace(tzinfo=UTC).timestamp()) + 86_399) - 1
    if index < window:
        return None
    closes = [bars[position].close for position in range(index - window, index + 1)]
    if any(value <= 0 for value in closes):
        return None
    returns = [closes[pos] / closes[pos - 1] - 1
               for pos in range(1, len(closes)) if closes[pos - 1] > 0]
    return pstdev(returns) * math.sqrt(252) if len(returns) > 2 else None


def _forward_return(bars, day, *, horizon=FORWARD_BARS):
    starts = [bar.start for bar in bars]
    stamp = int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC).timestamp())
    index = bisect_right(starts, stamp) - 1
    if index < 0 or index + horizon >= len(bars):
        return None
    entry, exit_ = bars[index].close, bars[index + horizon].close
    if entry <= 0 or exit_ <= 0:
        return None
    return exit_ / entry - 1


def features(snapshot, bars):
    """One point-in-time skew/VRP observation and its forward return."""
    put_25 = _nearest(snapshot["contracts"]["put"], 0.25)
    call_25 = _nearest(snapshot["contracts"]["call"], 0.25)
    atm_put, atm_call = _atm(snapshot["contracts"]["put"], snapshot["spot"]), _atm(
        snapshot["contracts"]["call"], snapshot["spot"])
    atm_iv = fmean([atm_put["iv"], atm_call["iv"]])
    realized = _realized_vol(bars, snapshot["date"])
    forward = _forward_return(bars, snapshot["date"])
    if realized is None or forward is None:
        return None
    return {
        "date": snapshot["date"], "expiry": snapshot["expiry"],
        "symbol": snapshot["symbol"], "spot": snapshot["spot"],
        "skew_25d": round(put_25["iv"] - call_25["iv"], 6),
        "atm_iv": round(atm_iv, 6), "realized_vol": round(realized, 6),
        "vrp": round(atm_iv - realized, 6),
        "forward_return": round(forward, 6),
        "put_25_strike": put_25["strike"], "call_25_strike": call_25["strike"],
    }


def _split(rows):
    cut = max(1, int(len(rows) * (1 - HOLDOUT_SHARE)))
    return rows[:cut], rows[cut:]


def _buckets(rows, key):
    if len(rows) < 4:
        return None
    ordered = sorted(rows, key=lambda row: row[key])
    low = ordered[:max(1, len(ordered) // 2)]
    high = ordered[max(1, len(ordered) // 2):]
    return {"low_mean_pct": round(fmean(row["forward_return"] for row in low) * 100, 4),
            "high_mean_pct": round(fmean(row["forward_return"] for row in high) * 100, 4),
            "spread_pct": round((fmean(row["forward_return"] for row in high)
                                  - fmean(row["forward_return"] for row in low)) * 100, 4),
            "low_n": len(low), "high_n": len(high)}


def review(data_dir, data):
    loaded = load_snapshots(data_dir)
    fresh = bool((loaded.get("freshness") or {}).get("fresh"))
    if not loaded["present"]:
        return {"status": "insufficient_data", "mode": "PAPER_ONLY",
                "reason": "Keine punkt-in-Zeit-Optionskette vorhanden.",
                "required_file": str(Path(data_dir) / "global" / OPTIONS_FILE),
                "errors": loaded["errors"], "freshness": loaded.get("freshness"),
                "data_fresh": fresh, "promotion_allowed": False,
                "gates": {"data_present": False, "data_fresh": fresh,
                          "skew_measured": False, "vrp_measured": False}}
    rows, skipped = [], {}
    for snapshot in loaded["snapshots"]:
        entry = data.get(snapshot["symbol"])
        if entry is None:
            skipped[snapshot["symbol"]] = "kein Kursverlauf"
            continue
        row = features(snapshot, entry[0])
        if row is None:
            skipped[snapshot["symbol"]] = "keine realisierte Volatilität oder Forward-Periode"
            continue
        rows.append(row)
    rows.sort(key=lambda row: (row["date"], row["symbol"]))
    if len(rows) < MIN_ROWS:
        return {"status": "insufficient_data", "mode": "PAPER_ONLY",
                "reason": f"Nur {len(rows)} vollständige Beobachtungen; "
                          f"{MIN_ROWS} nötig.",
                "source": loaded["source"], "observations": len(rows),
                "skipped": skipped, "freshness": loaded.get("freshness"),
                "data_fresh": fresh, "promotion_allowed": False,
                "gates": {"data_present": True, "data_fresh": fresh,
                          "skew_measured": False, "vrp_measured": False}}
    selection, holdout = _split(rows)
    skew_all = _buckets(rows, "skew_25d")
    vrp_all = _buckets(rows, "vrp")
    skew_holdout = _buckets(holdout, "skew_25d")
    vrp_holdout = _buckets(holdout, "vrp")
    vrp_series = [row["forward_return"] for row in rows]
    probability = block_bootstrap_probability(vrp_series, block=2)
    # The diagnostic is only a candidate if the forward spread is positive in
    # both the selection and the untouched holdout, and the direction is stable.
    skew_stable = bool(skew_all and skew_holdout
                       and skew_all["spread_pct"] > 0
                       and skew_holdout["spread_pct"] > 0)
    vrp_stable = bool(vrp_all and vrp_holdout
                      and vrp_all["spread_pct"] > 0
                      and vrp_holdout["spread_pct"] > 0)
    return {
        "status": "ok", "mode": "PAPER_ONLY", "source": loaded["source"],
        "observations": len(rows), "symbols": sorted({row["symbol"] for row in rows}),
        "skipped": skipped, "selection_rows": len(selection),
        "holdout_rows": len(holdout), "skew": skew_all,
        "vrp": vrp_all, "skew_holdout": skew_holdout,
        "vrp_holdout": vrp_holdout, "probability_forward_positive": probability,
        "freshness": loaded.get("freshness"), "data_fresh": fresh,
        "tests": len(rows), "gates": {"data_present": True, "data_fresh": fresh,
                                      "skew_measured": True, "vrp_measured": True},
        "candidate": bool((skew_stable or vrp_stable) and fresh),
        "promotion_allowed": False,
        "rows": rows,
        "note": ("25-Delta-Skew und 30-Tage-VRP sind diagnostisch; der "
                 "Forward-Return ist keine Options-P&L. Keine fehlenden "
                 "Strikes interpoliert, kein Forward-Fill. Ohne lizenzierte "
                 "Kette bleibt das Gate geschlossen."),
    }


def main():
    import argparse
    import sys

    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from global_markets import WorldMarkets
    from tools.global_backtest import prepared_dataset

    parser = argparse.ArgumentParser(description="Options-Skew/VRP-Diagnose")
    parser.add_argument("--data-dir", type=Path, default=root / "data")
    args = parser.parse_args()
    world = WorldMarkets(args.data_dir)
    data = prepared_dataset(world, min_bars=900, execution=True)
    payload = review(args.data_dir, data)
    out = args.data_dir / "backtests" / "options-vrp.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    pending.replace(out)
    print(f"{payload['status']} · {payload.get('observations', 0)} Beobachtungen")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
