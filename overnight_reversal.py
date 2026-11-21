"""Auction/overnight reversal with an explicit execution-data gate.

The signal is deliberately one session old: the *previous* session's intraday
move (close/open - 1) is known before today's close.  A trade is entered at
today's closing auction and exited at the next session's opening auction.  No
return from the signal session is used after the entry.

Yahoo daily OHLC is only a proxy for auction prints.  The module therefore
keeps two results separate:

* an exploratory daily-open/close measurement, labelled ``proxy_only``;
* a promotable measurement only when point-in-time closing and opening auction
  prints exist for the same symbol and session.

A proxy can never pass the gate.  The optional source is
``data/global/auctions.json``::

    {"source": "licensed venue auction file",
     "auctions": {"AAPL": {"2024-01-02": {"open": 185.1, "close": 186.4}}}}

The format is intentionally small.  Missing sessions are not forward-filled.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean, pstdev

from probability import benjamini_hochberg, block_bootstrap_probability

LOOKBACK = 20
ENTRY_Z = 1.0
DEFAULT_COSTS_BPS = 20.0
DEFAULT_BORROW_BPS = 100.0
MIN_TRADES = 30
HOLDOUT_SHARE = 0.40
AUCTION_FILE = "auctions.json"
MAX_BYTES = 16 * 1024 * 1024


def _iso(stamp):
    return datetime.fromtimestamp(stamp, UTC).date().isoformat()


def _number(value, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if not math.isfinite(value) or (positive and value <= 0):
        return None
    return value


def load_auctions(data_dir):
    """Load optional venue auction prints without inventing missing sessions."""
    path = Path(data_dir) / "global" / AUCTION_FILE
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("Auction-Datei zu groß.")
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"source": None, "auctions": {}, "present": False,
                "errors": {}, "path": str(path)}
    if not isinstance(payload, dict) or not isinstance(payload.get("auctions"), dict):
        return {"source": None, "auctions": {}, "present": False,
                "errors": {"file": "ungültiges Schema"}, "path": str(path)}
    clean, errors = {}, {}
    for raw_symbol, sessions in payload["auctions"].items():
        symbol = str(raw_symbol).strip().upper()
        if not symbol or not isinstance(sessions, dict):
            continue
        rows = {}
        for day, quote in sessions.items():
            if not isinstance(quote, dict):
                continue
            opening = _number(quote.get("open"), positive=True)
            closing = _number(quote.get("close"), positive=True)
            if opening is None or closing is None:
                continue
            try:
                datetime.strptime(str(day)[:10], "%Y-%m-%d")
            except ValueError:
                continue
            rows[str(day)[:10]] = {"open": opening, "close": closing}
        if rows:
            clean[symbol] = rows
        else:
            errors[symbol] = "keine vollständigen Open/Close-Auktionspaare"
    return {"source": payload.get("source"), "auctions": clean,
            "present": bool(clean), "errors": errors, "path": str(path)}


def _auction_price(auctions, symbol, day, field, fallback):
    quote = (auctions or {}).get(symbol, {}).get(day)
    if quote and quote.get(field):
        return float(quote[field]), True
    return float(fallback), False


def _zscore(values):
    if len(values) < 5:
        return None
    deviation = pstdev(values)
    if deviation <= 0:
        return None
    return (values[-1] - fmean(values)) / deviation


def symbol_rows(symbol, bars, *, auctions=None, lookback=LOOKBACK, entry_z=ENTRY_Z,
                costs_bps=DEFAULT_COSTS_BPS, borrow_bps=DEFAULT_BORROW_BPS):
    """Causal overnight trades for one symbol; signal uses the prior session."""
    if len(bars) < lookback + 4:
        return []
    intraday = [bar.close / bar.open - 1 if bar.open > 0 else None for bar in bars]
    rows = []
    for index in range(lookback + 1, len(bars) - 1):
        # Exclude the signal session itself from the rolling baseline; the
        # signal is the last observation, not a member of its own history.
        history = [value for value in intraday[index - lookback - 1:index - 1]
                   if value is not None and math.isfinite(value)]
        if len(history) < lookback:
            continue
        signal_value = intraday[index - 1]
        if signal_value is None:
            continue
        z = _zscore(history + [signal_value])
        if z is None or abs(z) < entry_z:
            continue
        # A negative prior intraday move reverses up; a positive one reverses
        # down.  The direction is set before the entry auction.
        direction = 1 if z <= -entry_z else -1
        entry_day, exit_day = _iso(bars[index].start), _iso(bars[index + 1].start)
        entry, entry_auction = _auction_price(auctions, symbol, entry_day,
                                               "close", bars[index].close)
        exit_, exit_auction = _auction_price(auctions, symbol, exit_day,
                                             "open", bars[index + 1].open)
        if entry <= 0 or exit_ <= 0:
            continue
        gross = direction * (exit_ / entry - 1)
        holding_days = max(1.0, (bars[index + 1].end - bars[index].start) / 86_400)
        borrow = (borrow_bps / 10_000 * holding_days / 365
                  if direction < 0 else 0.0)
        net = gross - 2 * costs_bps / 10_000 - borrow
        rows.append({
            "symbol": symbol, "signal_day": _iso(bars[index - 1].start),
            "entry": entry_day, "exit": exit_day,
            "entry_index": index, "exit_index": index + 1,
            "z": round(z, 4), "direction": direction,
            "gross_pct": round(gross * 100, 4),
            "borrow_pct": round(borrow * 100, 6),
            "net_pct": round(net * 100, 4),
            "holding_days": round(holding_days, 1),
            "auction_fill": bool(entry_auction and exit_auction),
            "proxy": not (entry_auction and exit_auction),
        })
    return rows


def _metrics(returns):
    if not returns:
        return None
    equity, peak, drawdown = 1.0, 1.0, 0.0
    for value in returns:
        equity *= 1 + value
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    probability = block_bootstrap_probability(returns, block=2)
    return {"trades": len(returns), "total_pct": round((equity - 1) * 100, 4),
            "mean_pct": round(fmean(returns) * 100, 4),
            "hit_rate": round(sum(1 for value in returns if value > 0) / len(returns), 4),
            "max_drawdown_pct": round(drawdown * 100, 4),
            "worst_pct": round(min(returns) * 100, 4),
            "probability_positive": probability}


def review(data, data_dir, *, lookback=LOOKBACK, entry_z=ENTRY_Z,
           costs_bps=DEFAULT_COSTS_BPS, borrow_bps=DEFAULT_BORROW_BPS):
    """Run every symbol on the same causal rule and keep proxy/gate separate."""
    loaded = load_auctions(data_dir)
    auctions = loaded["auctions"]
    rows, skipped = [], {}
    for symbol, (bars, _rules) in data.items():
        result = symbol_rows(symbol, bars, auctions=auctions, lookback=lookback,
                             entry_z=entry_z, costs_bps=costs_bps,
                             borrow_bps=borrow_bps)
        if result:
            rows.extend(result)
        else:
            skipped[symbol] = "zu wenige Bars oder kein Signal"
    usable = [row for row in rows if row.get("net_pct") is not None]
    if not usable:
        return {"status": "insufficient_data", "mode": "PAPER_ONLY",
                "reason": "Keine auswertbaren Overnight-Signale.",
                "auction_source": loaded.get("source"),
                "auction_data_present": bool(loaded.get("present")),
                "auction_fills": 0, "proxy_trades": 0,
                "skipped": skipped, "passed": [],
                "verdict": {"passes": False, "requires_real_auction_fills": True,
                            "proxy_can_pass": False},
                "promotion_allowed": False}
    returns = [row["net_pct"] / 100 for row in usable]
    metrics = _metrics(returns)
    per_symbol, p_values = {}, []
    for symbol in sorted({row["symbol"] for row in usable}):
        subset = [row for row in usable if row["symbol"] == symbol]
        values = [row["net_pct"] / 100 for row in subset]
        metrics_row = _metrics(values)
        if metrics_row is None:
            continue
        p = (1 - metrics_row["probability_positive"]
             if metrics_row["probability_positive"] is not None else 1.0)
        per_symbol[symbol] = metrics_row
        p_values.append(p)
    correction = benjamini_hochberg(p_values, alpha=0.10)
    for index, symbol in enumerate(list(per_symbol)):
        per_symbol[symbol]["q_value"] = correction["q_values"][index]
        per_symbol[symbol]["fdr_significant"] = index in correction["rejected"]
    ordered = sorted(usable, key=lambda row: (row["entry"], row["symbol"]))
    cut = int(len(ordered) * (1 - HOLDOUT_SHARE))
    holdout = _metrics([row["net_pct"] / 100 for row in ordered[cut:]])
    auction_fills = sum(1 for row in usable if row["auction_fill"])
    complete = bool(usable and auction_fills == len(usable))
    passed = bool(complete and metrics["trades"] >= MIN_TRADES
                  and metrics["total_pct"] > 0 and metrics["hit_rate"] > 0.53
                  and holdout and holdout["total_pct"] > 0
                  and any(row.get("fdr_significant") for row in per_symbol.values()))
    return {
        "status": "ok" if complete else "proxy_only",
        "mode": "PAPER_ONLY",
        "promotion_allowed": False,
        "auction_data_present": bool(loaded.get("present")),
        "auction_fills": auction_fills, "proxy_trades": len(usable) - auction_fills,
        "auction_source": loaded.get("source"),
        "auction_file": loaded.get("path"),
        "params": {"lookback": lookback, "entry_z": entry_z,
                   "costs_bps_per_side": costs_bps,
                   "short_borrow_bps_per_year": borrow_bps,
                   "signal_timing": "previous session intraday move, entry at today's close",
                   "holding": "close-to-next-open, no overnight forward fill"},
        "trades": len(usable), "metrics": metrics, "holdout": holdout,
        "per_symbol": per_symbol, "tests": correction["tests"],
        "rejected": len(correction["rejected"]),
        "passed": [symbol for symbol, row in per_symbol.items()
                   if row.get("fdr_significant")] if passed else [],
        "verdict": {"passes": passed, "requires_real_auction_fills": True,
                    "proxy_can_pass": False},
        "note": ("Yahoo open/close is a proxy, not an auction print. Ohne "
                 "punktgenaue Open-/Close-Auktionsdaten bleibt der Lauf "
                 "exploratorisch und darf nicht qualifizieren."),
        "rows": ordered,
    }


def main():
    import argparse
    import sys

    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from global_markets import WorldMarkets
    from tools.global_backtest import prepared_dataset

    parser = argparse.ArgumentParser(description="Auktions-/Overnight-Reversal")
    parser.add_argument("--data-dir", type=Path, default=root / "data")
    parser.add_argument("--costs", type=float, default=DEFAULT_COSTS_BPS)
    parser.add_argument("--borrow-bps", type=float, default=DEFAULT_BORROW_BPS)
    args = parser.parse_args()
    world = WorldMarkets(args.data_dir)
    data = prepared_dataset(world, min_bars=900, execution=True)
    payload = review(data, args.data_dir, costs_bps=args.costs,
                     borrow_bps=args.borrow_bps)
    out = args.data_dir / "backtests" / "overnight-reversal.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    pending.replace(out)
    print(f"{payload.get('status')} · {payload.get('trades', 0)} Trades · "
          f"Auktionsfills {payload.get('auction_fills', 0)} · "
          f"bestanden {len(payload.get('passed') or ())}")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
