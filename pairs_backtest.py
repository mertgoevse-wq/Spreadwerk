"""Walk-forward relative-value pairs with an explicit formation window.

A pair is only traded after an Engle-Granger test on the *previous* formation
window passes.  The test block that follows is untouched during formation, so
the cointegration decision and the hedge ratio cannot borrow the test's future.
Every pair pays both legs on entry and exit; the spread return is normalised to
one unit of gross exposure so pairs are comparable.

The engine is deliberately long/short in simulation.  That is a research
accounting convention, not permission to short: Spreadwerk stays PAPER_ONLY.
"""
from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from statistics import fmean, median, pstdev

from pairs import engle_granger
from probability import benjamini_hochberg, block_bootstrap_probability

FORMATION = 504
TRADE_WINDOW = 126
Z_WINDOW = 30
ENTRY_Z = 1.5
STOP_Z = 3.5
MAX_HOLD = 40
MIN_TRADES = 8
MAX_PAIRS_PER_CATEGORY = 12
# Annual fee on the short leg's market value.  This is a deliberately
# conservative placeholder for liquid large caps, not a securities-lending
# quote: no free, point-in-time borrow tape is available.  The review exposes
# the assumption and runs all pairs with it instead of silently setting the
# short leg's financing to zero.
DEFAULT_BORROW_BPS = 100.0


def align(first_bars, second_bars):
    left = {bar.start: bar for bar in first_bars}
    right = {bar.start: bar for bar in second_bars}
    days = sorted(set(left) & set(right))
    return days, [left[day] for day in days], [right[day] for day in days]


def _log_returns(bars):
    return [math.log(bars[index].close / bars[index - 1].close)
            for index in range(1, len(bars)) if bars[index - 1].close > 0 and bars[index].close > 0]


def _correlation(left, right):
    if len(left) != len(right) or len(left) < 30:
        return None
    mean_left, mean_right = fmean(left), fmean(right)
    covariance = sum((a - mean_left) * (b - mean_right) for a, b in zip(left, right))
    deviation = math.sqrt(sum((a - mean_left) ** 2 for a in left)
                          * sum((b - mean_right) ** 2 for b in right))
    return covariance / deviation if deviation > 0 else None


def formation_correlation(first_bars, second_bars):
    """Correlation on the first formation window only, before any test block."""
    _days, left, right = align(first_bars, second_bars)
    if len(left) < FORMATION + 60:
        return None
    return _correlation(_log_returns(left[:FORMATION]), _log_returns(right[:FORMATION]))


def _zscore(values):
    if len(values) < 5:
        return 0.0
    deviation = pstdev(values)
    return 0.0 if deviation == 0 else (values[-1] - fmean(values)) / deviation


def _metrics(trade_returns):
    if not trade_returns:
        return None
    equity, peak, drawdown = 1.0, 1.0, 0.0
    for value in trade_returns:
        equity *= 1 + value
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    return {"trades": len(trade_returns), "total_pct": round((equity - 1) * 100, 4),
            "mean_trade_pct": round(fmean(trade_returns) * 100, 4),
            "hit_rate": round(sum(1 for value in trade_returns if value > 0) / len(trade_returns), 4),
            "max_drawdown_pct": round(drawdown * 100, 4),
            "worst_trade_pct": round(min(trade_returns) * 100, 4),
            "probability_positive": block_bootstrap_probability(trade_returns, block=2)}


def walk_forward_pair(first_bars, second_bars, *, costs_bps=20.0,
                      borrow_bps=DEFAULT_BORROW_BPS,
                      formation=FORMATION, trade_window=TRADE_WINDOW,
                      z_window=Z_WINDOW, entry=ENTRY_Z, stop=STOP_Z,
                      max_hold=MAX_HOLD):
    """Form, test and trade a pair in rolling, strictly separated windows.

    Both legs pay entry and exit costs.  The short leg additionally accrues a
    simple annual borrow fee for its calendar holding period; no short rebate
    is assumed.  ``borrow_bps=0`` is kept only for a labelled sensitivity
    comparison, never as the headline result.
    """
    days, first, second = align(first_bars, second_bars)
    if len(days) < formation + 60:
        return None
    trades, blocks = [], []
    start = formation
    while start + 30 <= len(days):
        end = min(start + trade_window, len(days))
        train_first = [bar.close for bar in first[start - formation:start]]
        train_second = [bar.close for bar in second[start - formation:start]]
        try:
            test = engle_granger(train_first, train_second, max_half_life=60)
        except ValueError:
            start = end
            continue
        block = {"from": datetime.fromtimestamp(days[start], UTC).date().isoformat(),
                 "to": datetime.fromtimestamp(days[end - 1], UTC).date().isoformat(),
                 "adf_t": test["adf_t"], "half_life": test["half_life"],
                 "cointegrated": test["cointegrated"], "trades": 0}
        if not test["cointegrated"]:
            blocks.append(block)
            start = end
            continue
        beta = float(test["beta"])
        spread = [math.log(bar.close) - beta * math.log(first[index].close)
                  for index, bar in enumerate(second)]
        state, entry_index, hold = 0, None, 0
        for index in range(start, end - 1):
            window = spread[index - z_window + 1:index + 1]
            z = _zscore(window)
            if state == 0:
                if z <= -entry:
                    state, entry_index, hold = 1, index + 1, 0
                elif z >= entry:
                    state, entry_index, hold = -1, index + 1, 0
            else:
                hold += 1
                close_now = (abs(z) <= 0.0 or hold >= max_hold
                             or (state == 1 and z >= stop) or (state == -1 and z <= -stop))
                if close_now and entry_index is not None and index + 1 > entry_index:
                    # Exit at the close after the exit signal, not at the signal
                    # close itself.
                    exit_index = index + 1
                    gross = 0.0
                    for position in range(entry_index, exit_index + 1):
                        left = first[position].close / first[position - 1].close - 1
                        right = second[position].close / second[position - 1].close - 1
                        gross += state * (left - beta * right) / (1 + abs(beta))
                    holding_days = max(1.0, (second[exit_index].end
                                             - second[entry_index].start) / 86_400)
                    short_weight = (abs(beta) if state == 1 else 1.0) / (1 + abs(beta))
                    borrow = short_weight * borrow_bps / 10_000 * holding_days / 365
                    net = gross - 4 * costs_bps / 10_000 - borrow
                    trades.append({"entry": entry_index, "exit": exit_index,
                                   "direction": "long_spread" if state == 1 else "short_spread",
                                   "gross_pct": round(gross * 100, 4),
                                   "borrow_pct": round(borrow * 100, 6),
                                   "short_notional_pct": round(short_weight * 100, 4),
                                   "holding_days": round(holding_days, 1),
                                   "net_pct": round(net * 100, 4),
                                   "bars": exit_index - entry_index})
                    block["trades"] += 1
                    state, entry_index, hold = 0, None, 0
        blocks.append(block)
        start = end
    returns = [row["net_pct"] / 100 for row in trades]
    metrics = _metrics(returns)
    if metrics is None:
        return {"trades": 0, "metrics": None, "blocks": blocks,
                "reason": "Keine Cointegration in den Formationsfenstern."}
    # Keep the short-carry visible in the aggregate, not only in the raw trade
    # rows: a promising pair with a large borrow drag must not look free.
    metrics["gross_pct_total"] = round(sum(row["gross_pct"] for row in trades), 4)
    metrics["borrow_pct_total"] = round(sum(row["borrow_pct"] for row in trades), 4)
    metrics["borrow_pct_mean"] = round(metrics["borrow_pct_total"] / len(trades), 6)
    metrics["avg_short_notional_pct"] = round(
        sum(row["short_notional_pct"] for row in trades) / len(trades), 4)
    return {"trades": len(trades), "metrics": metrics, "blocks": blocks,
            "cointegrated_blocks": sum(1 for block in blocks if block["cointegrated"]),
            "rows": trades}


def candidate_pairs(data, *, per_category=MAX_PAIRS_PER_CATEGORY):
    """Pick pairs with the strongest formation-only correlation per category."""
    from global_markets import BY_SYMBOL

    by_category = {}
    for symbol in data:
        info = BY_SYMBOL.get(symbol)
        if info:
            by_category.setdefault(info.category, []).append(symbol)
    chosen = []
    for category, symbols in sorted(by_category.items()):
        scored = []
        for index, first in enumerate(sorted(symbols)):
            for second in sorted(symbols)[index + 1:]:
                correlation = formation_correlation(data[first][0], data[second][0])
                if correlation is not None:
                    scored.append((abs(correlation), first, second, correlation))
        scored.sort(reverse=True)
        chosen.extend({"category": category, "first": first, "second": second,
                       "formation_correlation": round(correlation, 4)}
                      for _score, first, second, correlation in scored[:per_category])
    return chosen


def review(data, *, costs_bps=20.0, borrow_bps=DEFAULT_BORROW_BPS,
           per_category=MAX_PAIRS_PER_CATEGORY):
    pairs = candidate_pairs(data, per_category=per_category)
    rows, failures = [], {}
    for pair in pairs:
        first = data.get(pair["first"])
        second = data.get(pair["second"])
        if first is None or second is None:
            continue
        try:
            result = walk_forward_pair(first[0], second[0], costs_bps=costs_bps,
                                       borrow_bps=borrow_bps)
        except (ValueError, KeyError, TypeError) as exc:
            failures[f"{pair['first']}/{pair['second']}"] = str(exc)[:120]
            continue
        if result is None:
            continue
        row = {**pair, **result}
        rows.append(row)
    usable = [row for row in rows if row.get("metrics")]
    p_values = [1 - row["metrics"]["probability_positive"]
                if row["metrics"]["probability_positive"] is not None else 1.0
                for row in usable]
    correction = benjamini_hochberg(p_values, alpha=0.10)
    for index, row in enumerate(usable):
        row["q_value"] = correction["q_values"][index]
        row["fdr_significant"] = index in correction["rejected"]
        metrics = row["metrics"]
        holdout_cut = int(len(row.get("rows") or ()) * 0.6)
        holdout = (row.get("rows") or ())[holdout_cut:]
        holdout_net = sum(item["net_pct"] for item in holdout) / 100 if holdout else 0.0
        row["holdout_trades"] = len(holdout)
        row["holdout_net_pct"] = round(holdout_net * 100, 4)
        row["passed"] = bool(metrics["trades"] >= MIN_TRADES
                             and metrics["total_pct"] > 0
                             and metrics["hit_rate"] > 0.50
                             and metrics["max_drawdown_pct"] < 25
                             and holdout_net > 0
                             and row["fdr_significant"])
    passed = [f"{row['first']}/{row['second']}" for row in usable if row["passed"]]
    return {"status": "ok", "mode": "PAPER_ONLY",
            "params": {"formation_bars": FORMATION, "trade_window": TRADE_WINDOW,
                       "z_window": Z_WINDOW, "entry_z": ENTRY_Z, "stop_z": STOP_Z,
                       "max_hold": MAX_HOLD, "costs_bps_per_leg": costs_bps,
                       "short_borrow_bps_per_year": borrow_bps,
                       "min_trades": MIN_TRADES},
            "candidates": len(pairs), "evaluated": len(usable),
            "with_trades": sum(1 for row in usable if row["trades"]),
            "failures": failures, "passed": passed,
            "tests": correction["tests"], "rejected": len(correction["rejected"]),
            "rows": sorted(rows, key=lambda row: (row.get("metrics") or {}).get("total_pct", -1e9),
                           reverse=True),
            "note": ("Formation und Handelsfenster sind getrennt; jede Seite zahlt "
                     "Einstieg und Ausstieg. Die kurze Seite zahlt zusätzlich eine "
                     "jährliche Borrow-Annahme ohne Rebate; das ist keine "
                     "Wertpapierleihe-Quote. Long/Short ist Papierbuchhaltung, keine "
                     "Short-Freigabe. Ohne delistete Titel bleibt Survivorship offen.")}


def main():
    import argparse
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from global_markets import WorldMarkets
    from tools.global_backtest import prepared_dataset

    parser = argparse.ArgumentParser(description="Walk-Forward-Pairs-Review")
    parser.add_argument("--data-dir", type=Path, default=root / "data")
    parser.add_argument("--costs", type=float, default=20.0)
    parser.add_argument("--borrow-bps", type=float, default=DEFAULT_BORROW_BPS)
    parser.add_argument("--per-category", type=int, default=MAX_PAIRS_PER_CATEGORY)
    args = parser.parse_args()
    world = WorldMarkets(args.data_dir)
    data = prepared_dataset(world, min_bars=900, execution=True)
    payload = review(data, costs_bps=args.costs, borrow_bps=args.borrow_bps,
                     per_category=args.per_category)
    out = args.data_dir / "backtests" / "pairs-review.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    print(f"{payload['candidates']} Kandidaten · {payload['with_trades']} mit Trades · "
          f"{len(payload['passed'])} bestanden")
    for row in payload["rows"][:10]:
        metrics = row.get("metrics")
        if metrics:
            print(f"  {row['first']}/{row['second']:<12} {metrics['trades']:>3} Trades  "
                  f"{metrics['total_pct']:>8.2f}%  Treffer {metrics['hit_rate']:.0%}  "
                  f"DD {metrics['max_drawdown_pct']:>5.1f}%  q {row['q_value']:.2f}  "
                  f"Borrow {metrics.get('borrow_pct_total', 0):>6.2f}% gesamt")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
