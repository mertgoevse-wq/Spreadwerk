"""Anchored ten-year walk-forward for the world-market strategy families.

The earlier world-market report selected a family per market on overlapping
folds and then looked at one holdout.  This tool answers a harder question:
what would a fixed, written-down selection rule have earned *after* costs if it
had been run every month on data that was available at that moment?

Rule, fixed before the run:

* start with 260 bars of warm-up and at least 504 bars of history,
* at every month end rank the twelve families by their trailing 252-day
  Sharpe ratio on a continuously invested paper curve,
* require the trailing two-year return to be positive and at least three entry
  signals in that window, otherwise hold cash,
* trade the chosen family for the next month and charge 30 bp when the family
  changes (15 bp to go to cash).

The first month used for a decision is therefore about three years into the
series; the remaining months are out of sample.  Nothing in the loop reads a
later bar, and the report keeps the monthly series so the claim can be checked.

Run::

    .\\.venv\\Scripts\\python.exe -X utf8 tools\\anchored_walk_forward.py --refresh
"""
from __future__ import annotations

import argparse
import json
import sys
from bisect import bisect_left, bisect_right
from datetime import UTC, datetime
from math import sqrt
from pathlib import Path
from statistics import fmean, pstdev
from time import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from global_markets import BY_SYMBOL, WorldMarkets  # noqa: E402
from model_features import BUY  # noqa: E402
from probability import (block_bootstrap_probability,  # noqa: E402
                         paired_edge_probability)
from strategies import SIGNALS  # noqa: E402
from walk_forward import Costs, simulate  # noqa: E402

WARMUP = 260
TRAIN = 504
VOL_WINDOW = 252
MIN_ENTRIES = 3
SWITCH_BPS = 30.0
EXIT_BPS = 15.0
KEEP_REPORTS = 3
FAMILIES = tuple(SIGNALS)


def month_key(stamp):
    return datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m")


def month_points(bars):
    """Last bar index of every calendar month, in order."""
    points = []
    for index, bar in enumerate(bars):
        key = month_key(bar.start)
        if points and points[-1][0] == key:
            points[-1] = (key, index)
        else:
            points.append((key, index))
    return points


def family_paths(bars, families, costs, warmup=WARMUP):
    """Continuously invested equity curves plus entry indices per family."""
    curves, entries = {}, {}
    for family in families:
        try:
            signals = SIGNALS[family](bars)
            curve = []
            simulate(bars, signals, warmup, len(bars) - 1, costs,
                     initial=1.0, equity=curve)
        except (ValueError, KeyError, AttributeError, TypeError):
            continue
        if len(curve) < 60:
            continue
        curves[family] = curve
        entries[family] = sorted(index for index, action in signals.items() if action == BUY)
    return curves, entries


def selection_score(curve, end, *, train=TRAIN, vol_window=VOL_WINDOW):
    """Trailing risk-adjusted return, or ``None`` without positive history."""
    start = end - train
    if start < 0 or end >= len(curve) or curve[start] <= 0 or curve[end] <= 0:
        return None
    if curve[end] / curve[start] - 1 <= 0:
        return None
    first = max(start + 1, end - vol_window + 1)
    returns = [curve[index] / curve[index - 1] - 1
               for index in range(first, end + 1) if curve[index - 1] > 0]
    if len(returns) < 60:
        return None
    deviation = pstdev(returns)
    if deviation <= 0:
        return None
    return fmean(returns) / deviation * sqrt(252)


def select_family(curves, entries, end, bar_end):
    """Highest trailing Sharpe among families with enough real entries."""
    best = None
    for family, curve in curves.items():
        entry_count = bisect_right(entries.get(family, ()), bar_end) \
            - bisect_left(entries.get(family, ()), bar_end - TRAIN)
        if entry_count < MIN_ENTRIES:
            continue
        score = selection_score(curve, end)
        if score is not None and (best is None or score > best[0]):
            best = (score, family)
    return best[1] if best else None


def walk_market(bars, *, families=None, costs=None, warmup=WARMUP):
    """Monthly out-of-sample policy rows for one market.

    Returns ``(rows, fixed)`` where ``rows`` hold the selected policy's net
    monthly return and ``fixed`` holds every family's monthly return for the
    benchmark table.  No row uses a bar after its own month end.
    """
    costs = costs or Costs(10, 5)
    families = tuple(families or FAMILIES)
    curves, entries = family_paths(bars, families, costs, warmup)
    points = [(key, index) for key, index in month_points(bars)
              if index - warmup >= TRAIN]
    rows, fixed = [], {family: [] for family in curves}
    previous = None
    for position in range(len(points) - 1):
        key, index = points[position]
        next_key, next_index = points[position + 1]
        curve_end, next_curve = index - warmup, next_index - warmup
        family = select_family(curves, entries, curve_end, index)
        if family is None:
            strategy = 0.0
            if previous is not None:
                strategy -= EXIT_BPS / 10_000
        else:
            curve = curves[family]
            if curve_end >= len(curve) or next_curve >= len(curve):
                continue
            strategy = curve[next_curve] / curve[curve_end] - 1
            if previous is not None and previous != family:
                strategy -= SWITCH_BPS / 10_000
        previous = family
        for name, curve in curves.items():
            if curve_end < len(curve) and next_curve < len(curve) and curve[curve_end] > 0:
                fixed[name].append((next_key, curve[next_curve] / curve[curve_end] - 1))
        if bars[index].close <= 0:
            continue
        passive = bars[next_index].close / bars[index].close - 1
        rows.append({"month": next_key, "strategy": strategy,
                     "passive": passive, "family": family})
    return rows, fixed


def summarize_monthly(series):
    """Compound a ``(month, return)`` series, with drawdown and bootstrap."""
    values = [value for _key, value in series]
    if not values:
        return None
    equity, peak, drawdown = 1.0, 1.0, 0.0
    for value in values:
        equity *= 1 + value
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    years = len(values) / 12
    cagr = (equity ** (1 / years) - 1) * 100 if years > 0 and equity > 0 else None
    return {
        "months": len(values),
        "total_pct": round((equity - 1) * 100, 4),
        "cagr_pct": round(cagr, 4) if cagr is not None else None,
        "max_drawdown_pct": round(drawdown * 100, 4),
        "mean_monthly_pct": round(fmean(values) * 100, 4),
        "worst_month_pct": round(min(values) * 100, 4),
        "best_month_pct": round(max(values) * 100, 4),
        "probability_positive": block_bootstrap_probability(values, block=3),
    }


def yearly_returns(series):
    groups = {}
    for key, value in series:
        groups.setdefault(key[:4], []).append(value)
    out = {}
    for year, values in sorted(groups.items()):
        equity = 1.0
        for value in values:
            equity *= 1 + value
        out[year] = round((equity - 1) * 100, 4)
    return out


def aggregate(results):
    """Equal-weight monthly portfolio and fixed-family benchmarks."""
    months = {}
    for rows, _fixed in results.values():
        for row in rows:
            slot = months.setdefault(row["month"], {"strategy": [], "passive": []})
            slot["strategy"].append(row["strategy"])
            slot["passive"].append(row["passive"])
    portfolio = sorted((key, fmean(values["strategy"]), fmean(values["passive"]))
                       for key, values in months.items())

    fixed_months = {family: {} for family in FAMILIES}
    for _rows, fixed in results.values():
        for family, series in fixed.items():
            for key, value in series:
                fixed_months[family].setdefault(key, []).append(value)
    fixed, fixed_series = {}, {}
    for family, by_month in fixed_months.items():
        series = sorted((key, fmean(values)) for key, values in by_month.items())
        if len(series) >= 12:
            fixed[family] = summarize_monthly(series)
            fixed_series[family] = series
    best_fixed = max(fixed, key=lambda name: (fixed[name]["cagr_pct"] or -999),
                     default=None)
    return portfolio, fixed, fixed_series, best_fixed


def market_summary(symbol, bars, rows):
    strategy = [(row["month"], row["strategy"]) for row in rows]
    passive = [(row["month"], row["passive"]) for row in rows]
    base = summarize_monthly(strategy)
    reference = summarize_monthly(passive)
    if base is None or reference is None:
        return None
    info = BY_SYMBOL.get(symbol)
    chosen = {}
    for row in rows:
        name = row["family"] or "cash"
        chosen[name] = chosen.get(name, 0) + 1
    return {
        "symbol": symbol,
        "name": info.name if info else symbol,
        "category": info.category if info else "?",
        "currency": info.currency if info else "?",
        "bars": len(bars),
        "months": base["months"],
        "strategy_total_pct": base["total_pct"],
        "passive_total_pct": reference["total_pct"],
        "excess_pct": round(base["total_pct"] - reference["total_pct"], 4),
        "max_drawdown_pct": base["max_drawdown_pct"],
        "probability_edge": paired_edge_probability(
            [value for _key, value in strategy],
            [value for _key, value in passive], block=3),
        "beats_passive": base["total_pct"] > reference["total_pct"],
        "selected": dict(sorted(chosen.items(), key=lambda item: -item[1])[:4]),
    }


def _prune(directory, keep=KEEP_REPORTS):
    for path in sorted(directory.glob("anchored-*.json"))[:-keep]:
        try:
            path.unlink()
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser(
        description="Anchored walk-forward über die Weltmärkte, monatlich neu gewählt")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--min-bars", type=int, default=900)
    parser.add_argument("--keep", type=int, default=KEEP_REPORTS)
    args = parser.parse_args()

    world = WorldMarkets(args.data_dir)
    status = None
    if args.refresh or (not any(world.directory.glob("*.json")) and not args.offline):
        print("Lade zehn Jahre weltweite Tagesdaten ...", flush=True)
        status = world.refresh(force=args.refresh, sleep_seconds=0.12)
        print(status["message"], flush=True)

    data = world.dataset(min_bars=max(WARMUP + TRAIN + 60, args.min_bars))
    if args.limit:
        data = dict(list(data.items())[:args.limit])
    started = time()
    results = {}
    failures = {}
    for position, (symbol, (bars, _rules)) in enumerate(sorted(data.items()), 1):
        try:
            rows, fixed = walk_market(bars)
        except (ValueError, KeyError, AttributeError, TypeError) as exc:
            failures[symbol] = str(exc)[:160]
            continue
        if len(rows) < 12:
            failures[symbol] = "Zu wenige Monate nach Anlaufzeit."
            continue
        results[symbol] = (rows, fixed)
        if position % 10 == 0:
            print(f"  {position}/{len(data)} Märkte", flush=True)

    portfolio, fixed, fixed_series, best_fixed = aggregate(results)
    strategy_series = [(key, value) for key, value, _passive in portfolio]
    passive_series = [(key, value) for key, _strategy, value in portfolio]
    strategy = summarize_monthly(strategy_series)
    passive = summarize_monthly(passive_series)
    if strategy is None or passive is None:
        raise SystemExit("Keine auswertbaren Monate nach Anlaufzeit.")

    edge = paired_edge_probability([value for _key, value in strategy_series],
                                   [value for _key, value in passive_series], block=3)
    markets = []
    for symbol, (rows, _fixed) in results.items():
        summary = market_summary(symbol, data[symbol][0], rows)
        if summary:
            markets.append(summary)
    markets.sort(key=lambda row: row["excess_pct"], reverse=True)

    watchlist = []
    try:
        latest = json.loads((args.data_dir / "backtests" / "world-latest.json")
                            .read_text(encoding="utf-8"))
        watchlist = list(latest.get("watchlist") or ())
        # The world report keeps the strongest selection result separate even
        # when it does not reach P(Edge) >= 0.90.  Show it here, not as passed.
        watchlist += [symbol for symbol in latest.get("holdout_candidates") or ()
                      if symbol not in watchlist]
    except (OSError, ValueError):
        pass
    watch_rows = [row for row in markets if row["symbol"] in watchlist]
    for row in watch_rows:
        row["passed"] = bool(row["excess_pct"] > 0
                             and (row["probability_edge"] or 0) >= 0.90
                             and row["max_drawdown_pct"] < 35)

    selection = {}
    for rows, _fixed in results.values():
        for row in rows:
            name = row["family"] or "cash"
            selection[name] = selection.get(name, 0) + 1

    dates = sorted({bar.start for bars, _rules in data.values() for bar in bars})
    report = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": "PAPER_ONLY",
        "source": "Yahoo Finance Tagesdaten, Landeswährung, adjustiert",
        "costs": {"fee_bps": 10, "slippage_bps": 5,
                  "switch_bps": SWITCH_BPS, "cash_exit_bps": EXIT_BPS},
        "rule": {
            "warmup_bars": WARMUP, "train_bars": TRAIN,
            "vol_window_bars": VOL_WINDOW, "min_entries": MIN_ENTRIES,
            "rebalance": "monthly", "anchor": "expanding, fixed start",
            "selection": "höchster 252-Tage-Sharpe bei positivem 504-Tage-Ergebnis",
            "fallback": "Cash ohne positiven Kandidaten",
        },
        "data": {
            "markets": len(results), "failed": failures,
            "from": datetime.fromtimestamp(dates[0], UTC).date().isoformat(),
            "until": datetime.fromtimestamp(dates[-1], UTC).date().isoformat(),
            "bars_min": min(len(bars) for bars, _rules in data.values()),
            "bars_max": max(len(bars) for bars, _rules in data.values()),
        },
        "portfolio": {
            **strategy,
            "first_month": strategy_series[0][0],
            "last_month": strategy_series[-1][0],
            "probability_edge_vs_passive": edge,
            "passive": passive,
            "yearly": yearly_returns(strategy_series),
            "monthly": [{"month": key, "strategy": round(value, 6),
                         "passive": round(reference, 6)}
                        for key, value, reference in portfolio],
        },
        "fixed_families": fixed,
        "fixed_monthly": {name: [[key, round(value, 6)] for key, value in series]
                           for name, series in fixed_series.items()},
        "best_fixed_family": best_fixed,
        "selection_counts": dict(sorted(selection.items(), key=lambda item: -item[1])),
        "markets": markets,
        "watchlist": watch_rows,
        "note": ("Angehängtes Walk-Forward: Auswahl nur aus Bars bis zum Monatsende, "
                 "Handel im Folgemonat, Kosten je Wechsel. Keine Echtgeldorder; ein "
                 "historischer Vorsprung ist kein Versprechen."),
    }
    directory = args.data_dir / "backtests"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    for name in (f"anchored-{stamp}.json", "anchored-latest.json"):
        pending = directory / (name + ".tmp")
        pending.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")),
                           encoding="utf-8")
        pending.replace(directory / name)
    _prune(directory, max(1, args.keep))

    print(f"\n{len(markets)} Märkte, {strategy['months']} Monate out-of-sample "
          f"({strategy_series[0][0]} bis {strategy_series[-1][0]}).")
    print(f"Portfolio {strategy['total_pct']:+.2f} %, CAGR {strategy['cagr_pct']:+.2f} %, "
          f"DD {strategy['max_drawdown_pct']:.1f} %, P(positiv) "
          f"{strategy['probability_positive']}, P(Edge) {edge}")
    print(f"Passiv    {passive['total_pct']:+.2f} %, CAGR {passive['cagr_pct']:+.2f} %, "
          f"DD {passive['max_drawdown_pct']:.1f} %")
    if best_fixed:
        print(f"Beste feste Familie (nachträglich): {best_fixed}")
    print(f"\n{'Markt':<22}{'Monate':>7}{'Strategie':>11}{'Passiv':>10}{'Excess':>9}"
          f"{'DD':>8}{'P(Edge)':>9}")
    for row in markets[:15]:
        print(f"{row['name'][:21]:<22}{row['months']:>7}{row['strategy_total_pct']:>10.2f}%"
              f"{row['passive_total_pct']:>9.2f}%{row['excess_pct']:>8.2f}%"
              f"{row['max_drawdown_pct']:>7.1f}%{(row['probability_edge'] or 0):>9.2f}")
    for row in watch_rows:
        print(f"Kandidat {row['name']}: {row['strategy_total_pct']:+.2f} % gegen Passiv "
              f"{row['passive_total_pct']:+.2f} %, Excess {row['excess_pct']:+.2f} %, "
              f"P {row['probability_edge']}, bestanden={row['passed']}")
    print(f"\nBericht: {directory / 'anchored-latest.json'} "
          f"({round(time() - started, 1)} s)")


if __name__ == "__main__":
    main()
