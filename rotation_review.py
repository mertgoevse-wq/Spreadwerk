"""Hard review of the cross-sectional momentum rotation.

The existing report shows a large positive path and a 70 %+ drawdown.  This
module asks the questions that path alone cannot answer:

* Does it survive 2x and 3x the assumed turnover cost?
* Does it beat an equal-weight universe with the same entry and exit rule?
* Is the result stable in a final window that is read only once?
* How much capital can it carry at 1 % of median daily traded value?
* How many titles existed at the start and at the end (survivorship)?

The ranking uses closes strictly before the rebalance; entry and exit happen at
the next open.  Nothing here is an order.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from statistics import fmean, median

from probability import block_bootstrap_probability

# Futures and index volume is reported in contracts or index units, not in
# deliverable notional.  A 1 %-of-ADV capacity from price * volume would be a
# lower bound with an unknown multiplier, so these categories are reported
# separately instead of setting the headline capacity.
RELIABLE_CAPACITY = {"Aktien USA", "Aktien Europa", "Krypto", "Devisen"}
DEFAULT_TOP = 5
DEFAULT_LOOKBACK = 120
DEFAULT_REBALANCE = 21
DEFAULT_COST_BPS = 10.0
WARMUP = 250
HOLDOUT_SHARE = 0.25
CAPITAL_EUR = 100_000.0
ADV_PARTICIPATION = 0.01
COST_LADDER = (10.0, 20.0, 30.0, 60.0)


def _price_index(bars):
    return {bar.start: index for index, bar in enumerate(bars)}


def _adv(bars, position, window=60):
    values = [bar.close * bar.volume for bar in bars[max(0, position - window + 1):position + 1]
              if bar.close > 0 and bar.volume > 0]
    return median(values) if values else None


def _ranked(series, index_by_day, day, lookback):
    ranked = []
    for symbol, bars in series.items():
        position = index_by_day[symbol].get(day)
        if position is None or position < max(lookback, 200):
            continue
        close = bars[position].close
        if close <= 0:
            continue
        average = fmean(bar.close for bar in bars[position - 199:position + 1])
        if close <= average:
            continue
        momentum = close / bars[position - lookback].close - 1
        ranked.append((momentum, symbol))
    ranked.sort(reverse=True)
    return ranked


def _period_growth(series, index_by_day, symbols, start_day, end_day):
    growth = []
    for symbol in symbols:
        bars = series[symbol]
        start = index_by_day[symbol].get(start_day)
        end = index_by_day[symbol].get(end_day)
        if start is None or end is None or start >= end:
            continue
        entry, exit_ = start + 1, end + 1
        if entry >= len(bars) or exit_ >= len(bars):
            continue
        if bars[entry].open <= 0:
            continue
        growth.append(bars[exit_].open / bars[entry].open)
    return growth


def _metrics(returns, period_days=DEFAULT_REBALANCE):
    if not returns:
        return None
    equity, peak, drawdown = 1.0, 1.0, 0.0
    for value in returns:
        equity *= 1 + value
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    years = len(returns) * period_days / 252
    cagr = (equity ** (1 / years) - 1) * 100 if years > 0 and equity > 0 else None
    return {"periods": len(returns), "total_pct": round((equity - 1) * 100, 4),
            "cagr_pct": round(cagr, 4) if cagr is not None else None,
            "max_drawdown_pct": round(drawdown * 100, 4),
            "worst_period_pct": round(min(returns) * 100, 4),
            "mean_period_pct": round(fmean(returns) * 100, 4),
            "probability_positive": block_bootstrap_probability(returns, block=2)}


def rotation_path(data, *, top=DEFAULT_TOP, lookback=DEFAULT_LOOKBACK,
                  rebalance=DEFAULT_REBALANCE, cost_bps=DEFAULT_COST_BPS,
                  capital=CAPITAL_EUR, start_fraction=0.0, end_fraction=1.0):
    """One rotation path plus its equal-weight and capacity references."""
    series = {symbol: bars for symbol, (bars, _rules) in data.items() if len(bars) > WARMUP + rebalance}
    if len(series) < top + 1:
        return None
    index_by_day = {symbol: _price_index(bars) for symbol, bars in series.items()}
    days = sorted({bar.start for bars in series.values() for bar in bars})
    starts = [day for day in days if day > 0 and day % 86_400 == 0]
    if len(starts) < WARMUP + rebalance * 4:
        return None
    points = list(range(WARMUP, len(starts) - rebalance, rebalance))
    if not points:
        return None
    first_point = int(len(points) * start_fraction)
    last_point = max(first_point + 1, int(len(points) * end_fraction))
    points = points[first_point:last_point]
    if not points:
        return None
    from global_markets import BY_SYMBOL

    equity, benchmark_equity = 1.0, 1.0
    returns, benchmark_returns, rows = [], [], []
    previous = set()
    capacities, by_category = [], {}
    excluded_categories = set()
    for point in points:
        day = starts[point]
        end_day = starts[min(point + rebalance, len(starts) - 1)]
        ranked = _ranked(series, index_by_day, day, lookback)
        chosen = [symbol for _score, symbol in ranked[:top]]
        benchmark_symbols = [symbol for _score, symbol in ranked]
        universe = set(chosen) | previous
        turnover = (len(set(chosen).symmetric_difference(previous)) / max(1, 2 * len(universe))
                    if universe else 0.0)
        cost = cost_bps / 10_000 * max(turnover, 0.0)
        equity *= 1 - cost
        growth = _period_growth(series, index_by_day, chosen, day, end_day)
        period = (fmean(growth) - 1) if growth else 0.0
        equity *= 1 + period
        returns.append(period)
        bench_growth = _period_growth(series, index_by_day, benchmark_symbols, day, end_day)
        benchmark_period = (fmean(bench_growth) - 1) if bench_growth else 0.0
        benchmark_equity *= 1 + benchmark_period
        benchmark_returns.append(benchmark_period)
        period_capacity = None
        if chosen and capital > 0:
            notionals, category_values, reliable = [], {}, True
            for symbol in chosen:
                bars = series[symbol]
                position = index_by_day[symbol].get(day)
                value = _adv(bars, position) if position is not None else None
                if value:
                    capacity = max(0.0, ADV_PARTICIPATION * value)
                    notionals.append(capacity)
                    category = getattr(BY_SYMBOL.get(symbol), "category", "?")
                    category_values[category] = min(category_values.get(category, capacity), capacity)
                    if category not in RELIABLE_CAPACITY:
                        reliable = False
                        excluded_categories.add(category)
                else:
                    reliable = False
            if len(notionals) == len(chosen):
                period_capacity = min(notionals) * len(chosen)
                capacities.append(period_capacity)
                if reliable:
                    for category, value in category_values.items():
                        by_category[category] = min(by_category.get(category, value), value * len(chosen))
        rows.append({"day": datetime.fromtimestamp(day, UTC).date().isoformat(),
                     "end": datetime.fromtimestamp(end_day, UTC).date().isoformat(),
                     "chosen": chosen, "turnover": round(turnover, 4),
                     "cost_pct": round(cost * 100, 4),
                     "period_pct": round(period * 100, 4),
                     "equal_weight_pct": round(benchmark_period * 100, 4),
                     "capacity_eur": round(period_capacity, 2) if period_capacity else None})
        previous = set(chosen)
    if len(returns) < 6:
        return None
    first_day, last_day = starts[points[0]], starts[min(points[-1] + rebalance, len(starts) - 1)]
    years = (last_day - first_day) / (365.25 * 86_400)
    policy = _metrics(returns)
    benchmark = _metrics(benchmark_returns)
    if policy and years > 0 and equity > 0:
        policy["years"] = round(years, 3)
        policy["cagr_pct"] = round((equity ** (1 / years) - 1) * 100, 4)
        policy["total_pct"] = round((equity - 1) * 100, 4)
    policy["equal_weight"] = benchmark
    policy["excess_vs_equal_weight_pct"] = round(policy["total_pct"] - benchmark["total_pct"], 4)
    return {"policy": policy, "rows": rows, "turnover": round(fmean(row["turnover"] for row in rows), 4),
            "capacity": {"min_eur": round(min(capacities), 2) if capacities else None,
                         "median_eur": round(median(capacities), 2) if capacities else None,
                         "core_min_eur": round(min(by_category.values()), 2) if by_category else None,
                         "core_by_category": {key: round(value, 2)
                                              for key, value in sorted(by_category.items())},
                         "excluded_categories": sorted(excluded_categories),
                         "participation_limit": ADV_PARTICIPATION},
            "universe": {"start": len(_ranked(series, index_by_day, starts[points[0]], lookback)),
                         "end": len(_ranked(series, index_by_day, starts[points[-1]], lookback)),
                         "symbols_with_bars": len(series)}}


def _slice(rows, start_fraction, end_fraction):
    first = int(len(rows) * start_fraction)
    last = int(len(rows) * end_fraction)
    return rows[first:last]


def _subset_metrics(rows):
    values = [row["period_pct"] / 100 for row in rows]
    benchmark = [row["equal_weight_pct"] / 100 for row in rows]
    policy = _metrics(values)
    reference = _metrics(benchmark)
    if policy is None or reference is None:
        return None
    policy["equal_weight"] = reference
    policy["excess_vs_equal_weight_pct"] = round(policy["total_pct"] - reference["total_pct"], 4)
    return policy


def review(data, *, top=DEFAULT_TOP, lookback=DEFAULT_LOOKBACK,
           rebalance=DEFAULT_REBALANCE, capital=CAPITAL_EUR):
    base = rotation_path(data, top=top, lookback=lookback, rebalance=rebalance,
                         cost_bps=DEFAULT_COST_BPS, capital=capital)
    if base is None:
        return {"status": "insufficient_data",
                "reason": "Zu wenige Märkte oder Perioden für eine Rotation."}
    ladder = {}
    for cost in COST_LADDER:
        path = rotation_path(data, top=top, lookback=lookback, rebalance=rebalance,
                             cost_bps=cost, capital=capital)
        ladder[f"{cost:g}bp"] = path["policy"] if path else None
    selection = _subset_metrics(_slice(base["rows"], 0.0, 1 - HOLDOUT_SHARE))
    holdout = _subset_metrics(_slice(base["rows"], 1 - HOLDOUT_SHARE, 1.0))
    stressed = ladder.get("20bp") or {}
    capacity = base["capacity"]["core_min_eur"]
    verdict = {
        "positive_at_1x": (ladder.get("10bp") or {}).get("total_pct", 0) > 0,
        "positive_at_2x": (ladder.get("20bp") or {}).get("total_pct", 0) > 0,
        "positive_at_3x": (ladder.get("30bp") or {}).get("total_pct", 0) > 0,
        "beats_equal_weight_at_2x": (stressed.get("excess_vs_equal_weight_pct") or 0) > 0,
        "holdout_positive": (holdout or {}).get("total_pct", 0) > 0,
        "holdout_beats_equal_weight": (holdout or {}).get("excess_vs_equal_weight_pct") or 0,
        "drawdown_under_25": (stressed.get("max_drawdown_pct") or 100) < 25,
        "capacity_over_100k": bool(capacity and capacity >= CAPITAL_EUR),
        "capacity_scope": "nur Aktien, Krypto und Devisen; Futures/Indizes ausgeschlossen",
    }
    verdict["passes"] = bool(all(value for key, value in verdict.items()
                                 if key != "holdout_beats_equal_weight"))
    return {
        "status": "ok", "mode": "PAPER_ONLY",
        "params": {"top": top, "lookback": lookback, "rebalance_days": rebalance,
                   "cost_bps": DEFAULT_COST_BPS, "capital_eur": capital,
                   "holdout_share": HOLDOUT_SHARE},
        "periods": base["policy"]["periods"], "years": base["policy"]["years"],
        "base": base["policy"], "period_returns": [row["period_pct"] / 100
                                                       for row in base["rows"]],
        "cost_ladder": ladder,
        "selection": selection, "holdout": holdout,
        "turnover": base["turnover"], "capacity": base["capacity"],
        "universe": base["universe"],
        "verdict": verdict,
        "note": ("Gleiche Entry-/Exit-Regel für Rotation und Gleichgewichtung. "
                 "Kapazität ist 1 % des medianen Tagesumsatzes je Position. "
                 "Survivorship bleibt offen, bis delistete Titel im Register stehen."),
    }


def main():
    import argparse
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from execution_reality import execution_costs
    from global_markets import WorldMarkets
    from tools.global_backtest import prepared_dataset

    parser = argparse.ArgumentParser(description="Harte Prüfung der Cross-Sectional-Rotation")
    parser.add_argument("--data-dir", type=Path, default=root / "data")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP)
    parser.add_argument("--lookback", type=int, default=DEFAULT_LOOKBACK)
    parser.add_argument("--rebalance", type=int, default=DEFAULT_REBALANCE)
    args = parser.parse_args()
    world = WorldMarkets(args.data_dir)
    data = prepared_dataset(world, min_bars=900, execution=True)
    payload = review(data, top=args.top, lookback=args.lookback, rebalance=args.rebalance)
    out = args.data_dir / "backtests" / "rotation-review.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    if payload["status"] != "ok":
        print(payload["reason"])
        return
    print(f"{payload['periods']} Perioden · {payload['years']} Jahre · "
          f"Umschlag {payload['turnover']:.1%}")
    for label, metrics in payload["cost_ladder"].items():
        if metrics:
            print(f"  {label:>5}  {metrics['total_pct']:>10.2f}%  "
                  f"CAGR {metrics['cagr_pct']:>7.2f}%  DD {metrics['max_drawdown_pct']:>6.1f}%  "
                  f"gegen Gleichgewicht {metrics['excess_vs_equal_weight_pct']:>9.2f} pp")
    capacity = payload["capacity"]["core_min_eur"]
    print(f"  Holdout {payload['holdout']['total_pct']:+.2f}% · "
          f"Kapazität {capacity:,.0f} €" if capacity else
          f"  Holdout {payload['holdout']['total_pct']:+.2f}% · Kapazität unbekannt")
    print(f"  Bestanden: {payload['verdict']['passes']}")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
