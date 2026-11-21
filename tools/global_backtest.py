"""World-market backtests with identical costs and explicit evidence.

Run after ``WorldMarkets`` has filled its local cache::

    .\\.venv\\Scripts\\python.exe -X utf8 tools\\global_backtest.py --refresh

The tool evaluates every causal strategy family on every cached world market
with the shared portfolio engine, then reports a block-bootstrap probability
that a policy really beats passive holding after fees and slippage.  It also
tests a cross-sectional rotation across all markets.  Files stay deliberately
small: one latest report plus at most three dated snapshots under
``data/backtests``.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from time import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from execution_reality import FxConverter, audit, calendar_issues, execution_costs  # noqa: E402
from global_markets import BY_SYMBOL, WorldMarkets  # noqa: E402
from model_features import BUY, SELL  # noqa: E402
from probability import (benjamini_hochberg, block_bootstrap_probability,  # noqa: E402
                         paired_edge_probability)
from strategies import SIGNALS  # noqa: E402
from walk_forward import Costs, evaluate_market, simulate  # noqa: E402

FAMILIES = tuple(SIGNALS)
KEEP_REPORTS = 3


def _windows(length, warmup, folds):
    usable = length - warmup
    if usable < folds * 30:
        return []
    size = usable // folds
    return [(warmup + index * size, warmup + (index + 1) * size - 1) for index in range(folds)]


def _returns(series):
    return [series[index] / series[index - 1] - 1
            for index in range(1, len(series)) if series[index - 1] > 0]


def _best_family(result, *, selection_folds=None):
    """Rank families on the selection folds only; the last fold stays unseen."""
    rows = [row for row in result.get("families", ()) if "folds" in row]
    if not rows:
        return None
    def score(row):
        folds = row["folds"][:selection_folds] if selection_folds else row["folds"]
        endings = [fold["base"]["ending_eur"] for fold in folds]
        return (sum(1 for value in endings if value > 25), min(endings), median(endings))
    return max(rows, key=score)


def _selection_evidence(bars, family, windows, costs):
    """Paired bootstrap on the selection window only, never on the last fold."""
    if len(windows) < 2:
        return None
    first, last = windows[0][0], windows[-2][1]
    signals = SIGNALS[family](bars)
    curve, passive = [], []
    simulate(bars, signals, first, last, costs, equity=curve)
    simulate(bars, {first: BUY}, first, last, costs, equity=passive)
    strategy_returns, passive_returns = _returns(curve), _returns(passive)
    probability = paired_edge_probability(strategy_returns, passive_returns)
    return {"probability_edge": probability,
            "return_pct": round((curve[-1] / 25 - 1) * 100, 4) if curve else None,
            "samples": len(strategy_returns),
            "from_bar": first, "to_bar": last}


def prepared_dataset(world, *, min_bars, execution=False, converter=None):
    """Optionally convert every non-FX market to EUR before evaluation."""
    data = world.dataset(min_bars=min_bars)
    if not execution:
        return data
    if converter is None:
        from ecb_fx import load_ecb
        try:
            ecb = load_ecb(world.directory.parent)
        except (OSError, ValueError):
            ecb = None
        converter = FxConverter(world.series, ecb=ecb)
    prepared = {}
    for symbol, (bars, rules) in data.items():
        info = BY_SYMBOL.get(symbol)
        converted = (converter.convert(bars, info.currency, info.category)
                     if info else bars)
        if converted and len(converted) >= min_bars:
            prepared[symbol] = (converted, rules)
    return prepared


def evaluate_markets(world, *, folds=3, min_bars=400, costs=None, limit=None,
                     execution=False, data=None, quality_data=None):
    costs = costs or Costs(10, 5)
    data = prepared_dataset(world, min_bars=min_bars, execution=execution) if data is None else data
    if limit:
        data = dict(list(data.items())[:limit])
    rows, failures = [], {}
    for symbol, (bars, rules) in data.items():
        info = BY_SYMBOL.get(symbol)
        name = info.name if info else symbol
        market_costs = execution_costs(info, bars) if execution and info else costs
        quality_bars = (quality_data.get(symbol, (bars, rules))[0]
                        if quality_data else bars)
        quality = (calendar_issues(quality_bars, info.category) if execution and info
                   else {"calendar_ok": True, "max_gap_days": None})
        try:
            result = evaluate_market(symbol, bars, folds=folds, costs=market_costs)
        except (ValueError, KeyError, AttributeError, TypeError) as exc:
            failures[symbol] = str(exc)[:160]
            continue
        windows = _windows(len(bars), 80, folds)
        if len(windows) < 2:
            failures[symbol] = "Zu wenige Folds fuer Auswahl und Holdout."
            continue
        # With three folds, selection uses the first two; the third is holdout.
        selection_count = len(windows) - 1
        best = _best_family(result, selection_folds=selection_count)
        if best is None:
            failures[symbol] = "Keine auswertbare Familie."
            continue
        selection = best["folds"][:selection_count]
        positive = sum(1 for fold in selection if fold["base"]["ending_eur"] > 25)
        beats = sum(1 for fold in selection if fold["over_passive_eur"] > 0)
        evidence = _selection_evidence(bars, best["family"], windows, market_costs)
        probability = (evidence or {}).get("probability_edge")
        # Qualification is decided on the selection folds only.  The last fold
        # exists in the report solely as a separately requested holdout check.
        qualified = bool(positive == selection_count and beats == selection_count
                         and quality["calendar_ok"]
                         and probability is not None and probability >= 0.90)
        rows.append({
            "symbol": symbol, "name": name, "category": info.category if info else "?",
            "currency": info.currency if info else "?",
            "reporting_currency": "EUR" if execution else (info.currency if info else "?"),
            "execution_costs": {"fee_bps": market_costs.fee_bps,
                                "slippage_bps": market_costs.slippage_bps},
            "data_quality": "ok" if quality["calendar_ok"] else "gap",
            "max_gap_days": quality["max_gap_days"],
            "bars": len(bars), "data_from": bars[0].start, "data_until": bars[-1].end,
            "qualified": qualified,
            "selection": {"folds": selection_count,
                          "until_bar": windows[-2][1],
                          "holdout_from_bar": windows[-1][0]},
            "best": {"family": best["family"],
                     "positive_folds": positive,
                     "folds": selection_count,
                     "beats_passive_folds": beats,
                     "median_return_pct": round(median(fold["base"]["return_pct"]
                                                        for fold in selection), 4),
                     "max_drawdown_pct": max(fold["base"]["max_drawdown_pct"]
                                             for fold in selection),
                     "probability_edge": probability,
                     "evidence": evidence},
            "families": [{"family": row["family"],
                          "positive_folds": sum(1 for fold in row["folds"][:selection_count]
                                                if fold["base"]["ending_eur"] > 25),
                          "folds": selection_count,
                          "beats_passive_folds": sum(1 for fold in row["folds"][:selection_count]
                                                     if fold["over_passive_eur"] > 0),
                          "max_drawdown_pct": max(fold["base"]["max_drawdown_pct"]
                                                  for fold in row["folds"][:selection_count]),
                          "selected": row["family"] == best["family"]}
                         for row in result.get("families", ()) if "folds" in row],
        })
    rows.sort(key=lambda row: ((row["best"]["probability_edge"] or 0),
                               row["best"]["median_return_pct"]), reverse=True)
    # Control the false discovery rate across every market we just searched.
    p_values = [1 - row["best"]["probability_edge"] if row["best"]["probability_edge"] is not None
                else 1.0 for row in rows]
    correction = benjamini_hochberg(p_values, alpha=0.10)
    for index, row in enumerate(rows):
        row["q_value"] = correction["q_values"][index] if index < len(correction["q_values"]) else 1.0
        row["fdr_significant"] = index in correction["rejected"]
        row["qualified"] = bool(row["qualified"]) and row["fdr_significant"]
        row["watchlist"] = bool(row["data_quality"] == "ok"
                                and (row["best"]["probability_edge"] or 0) >= 0.90)
    return rows, failures, correction


def rotation_backtest(data, *, top=5, lookback=120, rebalance=21, fee_bps=10):
    """Cross-sectional momentum: hold the strongest markets, cash the rest.

    Ranking uses only closes known before the rebalance.  Each sleeve pays the
    fee once per change, so turnover is charged instead of assumed away.
    """
    if len(data) < 6:
        return None
    series = {symbol: bars for symbol, (bars, _rules) in data.items()}
    index_by_day = {symbol: {bar.start: index for index, bar in enumerate(bars)}
                    for symbol, bars in series.items()}
    days = sorted({bar.start for bars in series.values() for bar in bars})
    starts = [day for day in days if 0 < day and day % 86_400 == 0]
    if len(starts) < 260:
        return None
    equity, curve, holdings = 1.0, [], set()
    rebalance_points = list(range(250, len(starts) - rebalance, rebalance))
    monthly_returns = []
    for point in rebalance_points:
        day = starts[point]
        ranked = []
        for symbol, bars in series.items():
            position = index_by_day[symbol].get(day)
            if position is None or position < max(lookback, 200):
                continue
            close = bars[position].close
            if close <= 0 or close <= sum(bar.close for bar in bars[position - 199:position + 1]) / 200:
                continue
            momentum = close / bars[position - lookback].close - 1
            ranked.append((momentum, symbol))
        chosen = {symbol for _score, symbol in sorted(ranked, reverse=True)[:top]}
        turnover = len(chosen.symmetric_difference(holdings)) / max(1, 2 * len(chosen | holdings))
        equity *= 1 - fee_bps / 10_000 * max(turnover, 0.0)
        holdings = chosen
        end_day = starts[min(point + rebalance, len(starts) - 1)]
        growth = []
        for symbol in chosen:
            bars = series[symbol]
            start_position = index_by_day[symbol].get(day)
            end_position = index_by_day[symbol].get(end_day)
            if start_position is None or end_position is None or start_position >= end_position:
                continue
            # Rank on the month-end close, but enter and exit at the next open:
            # the close that produced the signal is not tradable at that same moment.
            entry = start_position + 1
            exit_ = end_position + 1
            if entry >= len(bars) or exit_ >= len(bars):
                continue
            growth.append(bars[exit_].open / bars[entry].open)
        if growth:
            month_return = sum(growth) / len(growth) - 1
            equity *= 1 + month_return
            monthly_returns.append(month_return)
        curve.append(equity)
    if len(monthly_returns) < 6:
        return None
    peak, drawdown = 1.0, 0.0
    for value in curve:
        peak = max(peak, value)
        drawdown = max(drawdown, 1 - value / peak)
    # 21-day periods are not calendar months; annualise on the real time span.
    first_day = starts[rebalance_points[0]]
    last_day = starts[min(rebalance_points[-1] + rebalance, len(starts) - 1)]
    years = (last_day - first_day) / (365.25 * 86_400)
    cagr = (equity ** (1 / years) - 1) * 100 if years > 0 and equity > 0 else None
    return {"periods": len(monthly_returns), "period_days": rebalance,
            "years": round(years, 3), "total_pct": round((equity - 1) * 100, 4),
            "cagr_pct": round(cagr, 4) if cagr is not None else None,
            "max_drawdown_pct": round(drawdown * 100, 4),
            "probability_positive": block_bootstrap_probability(monthly_returns, block=1),
            "last_holdings": sorted(holdings), "top": top, "lookback_days": lookback,
            "fee_bps": fee_bps,
            "note": "Rotation alle 21 Kalendertage, Gebühr je Umschichtung; keine Echtgeldorder."}


def holdout_check(bars, family, first, *, costs=None):
    """Test one already selected family on the unseen final fold.

    No family choice happens here: the caller passes the family that was
    selected on the earlier folds.  This function is the only place where the
    last fold is read, and its result never feeds back into qualification.
    """
    costs = costs or Costs(10, 5)
    if family not in SIGNALS or not 0 < first < len(bars) - 120:
        return None
    signals = SIGNALS[family](bars)
    curve, passive = [], []
    base = simulate(bars, signals, first, len(bars) - 1, costs, equity=curve)
    reference = simulate(bars, {first: BUY}, first, len(bars) - 1, costs, equity=passive)
    probability = paired_edge_probability(_returns(curve), _returns(passive))
    return {
        "family": family,
        "from": datetime.fromtimestamp(bars[first].start, UTC).date().isoformat(),
        "until": datetime.fromtimestamp(bars[-1].end, UTC).date().isoformat(),
        "strategy_eur": base["ending_eur"], "passive_eur": reference["ending_eur"],
        "over_passive_eur": round(base["ending_eur"] - reference["ending_eur"], 4),
        "max_drawdown_pct": base["max_drawdown_pct"], "round_trips": base["round_trips"],
        "probability_edge": probability,
        "passed": bool(base["ending_eur"] > reference["ending_eur"]
                       and base["round_trips"] > 0
                       and base["max_drawdown_pct"] < 25
                       and probability is not None and probability >= 0.90),
    }


def _prune(directory, keep=KEEP_REPORTS):
    dated = sorted(directory.glob("world-*.json"))
    for path in dated[:-keep]:
        try:
            path.unlink()
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser(description="Weltmarkt-Backtests mit Kosten und Bootstrap-Wahrscheinlichkeit")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--folds", type=int, default=3)
    parser.add_argument("--min-bars", type=int, default=400)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--refresh", action="store_true", help="Kurse vor dem Lauf neu laden")
    parser.add_argument("--offline", action="store_true", help="Nur den lokalen Zwischenspeicher nutzen")
    parser.add_argument("--keep", type=int, default=KEEP_REPORTS)
    parser.add_argument("--no-rotate", action="store_true", help="Rotationsstrategie überspringen")
    parser.add_argument("--local-currency", action="store_true",
                        help="Ohne EUR-Umrechnung und ohne marktspezifische Ausführungskosten rechnen")
    args = parser.parse_args()

    from cost_calibration import apply_to_execution
    apply_to_execution(args.data_dir)
    world = WorldMarkets(args.data_dir)
    needs_data = not any(world.directory.glob("*.json"))
    status = None
    if args.refresh or (needs_data and not args.offline):
        print("Lade weltweite Tagesdaten ...", flush=True)
        status = world.refresh(force=args.refresh, sleep_seconds=0.15)
        print(status["message"], flush=True)
    started = time()
    execution = not args.local_currency
    from ecb_fx import load_ecb
    ecb = load_ecb(args.data_dir) if execution else None
    if ecb is not None and not args.offline and not ecb.load():
        ecb.refresh()
    converter = FxConverter(world.series, ecb=ecb) if execution else None
    data = prepared_dataset(world, min_bars=max(250, args.min_bars), execution=execution,
                            converter=converter)
    # Quality is a property of the observed source series, not of bars removed
    # later by an unavailable FX conversion.  Keep the raw series for that check.
    quality_data = (world.dataset(min_bars=max(250, args.min_bars))
                    if execution else None)
    if args.limit:
        data = dict(list(data.items())[:args.limit])
    rows, failures, correction = evaluate_markets(
        world, folds=max(2, args.folds), min_bars=max(250, args.min_bars),
        limit=args.limit or None, execution=execution, data=data,
        quality_data=quality_data)
    watchlist = [row for row in rows if row["watchlist"]]
    # Even without a P(Edge) >= 0.90 candidate, the three strongest selection
    # results get the separate holdout check.  This is the only place the last
    # fold is read, and it never feeds back into qualification.
    holdout_rows = rows[:3]
    for row in holdout_rows:
        entry = data.get(row["symbol"])
        if entry is None:
            continue
        info = BY_SYMBOL.get(row["symbol"])
        market_costs = execution_costs(info, entry[0]) if execution and info else None
        row["holdout"] = holdout_check(entry[0], row["best"]["family"],
                                       row["selection"]["holdout_from_bar"],
                                       costs=market_costs)
    rotation = None if args.no_rotate else rotation_backtest(data)
    report = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": "PAPER_ONLY",
        "source": ("Yahoo Finance Tagesdaten, adjustiert, in EUR mit Vortagesschluss"
                   if execution else "Yahoo Finance Tagesdaten, Landeswährung"),
        "costs": ({"model": "pro Markt: 10 bp Gebühr + halber Spread + Square-Root-Impact",
                   "stress": "doppelte Kosten in jedem Fold"}
                  if execution else
                  {"fee_bps": 10, "slippage_bps": 5, "stress": "doppelte Kosten in jedem Fold"}),
        "universe": len(BY_SYMBOL), "evaluated": len(rows), "failed": failures,
        "qualified": [row["symbol"] for row in rows if row["qualified"]],
        "watchlist": [row["symbol"] for row in rows if row["watchlist"]],
        "data_quality_issues": [row["symbol"] for row in rows
                               if row["data_quality"] != "ok"],
        "holdout_candidates": [row["symbol"] for row in holdout_rows],
        "holdout_passed": [row["symbol"] for row in rows
                           if (row.get("holdout") or {}).get("passed")],
        "multiple_testing": {"method": "Benjamini-Hochberg", "alpha": correction["alpha"],
                             "tests": correction["tests"], "rejected": len(correction["rejected"])},
        "probability_threshold": 0.90, "folds": args.folds,
        "selection_rule": ("P(Edge) und Qualifikation nur aus den ersten N-1 Folds; "
                           "der letzte Fold erscheint ausschliesslich im Holdout-Block."),
        "selection_folds": max(1, args.folds - 1), "holdout_folds": 1,
        "duration_s": round(time() - started, 2), "refresh": status,
        "markets": rows, "leaders": rows[:12], "rotation": rotation,
        "note": ("Kein Ergebnis ist eine Echtgeldorder. Positiv heißt: nach Gebühren, "
                 "Slippage und Stresskosten über Passiv, mit Bootstrap-Wahrscheinlichkeit."),
    }
    if execution:
        report["execution"] = {key: value for key, value in
                               audit(data, quality_data=quality_data, fx=converter).items()
                               if key != "rows"}
        if ecb is not None:
            report["execution"]["ecb"] = ecb.status()
    directory = args.data_dir / "backtests"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    for name in (f"world-{stamp}.json", "world-latest.json"):
        pending = directory / (name + ".tmp")
        pending.write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")),
                           encoding="utf-8")
        pending.replace(directory / name)
    _prune(directory, max(1, args.keep))

    print(f"\n{len(rows)} Märkte ausgewertet, {len(failures)} nicht auswertbar, "
          f"{len(report['qualified'])} nach FDR qualifiziert, "
          f"{len(report['watchlist'])} auf der Beobachtungsliste (P >= 0,90).")
    print(f"{'Markt':<22}{'Klasse':<14}{'Familie':<16}{'Folds':>6}{'vs. Passiv':>12}"
          f"{'Rendite':>10}{'DD':>8}{'P(Edge)':>9}{'q':>7}")
    for row in rows[:20]:
        best = row["best"]
        print(f"{row['name'][:21]:<22}{row['category'][:13]:<14}{best['family'][:15]:<16}"
              f"{str(best['positive_folds']) + '/' + str(best['folds']):>6}"
              f"{str(best['beats_passive_folds']) + '/' + str(best['folds']):>12}"
              f"{best['median_return_pct']:>9.2f}%{best['max_drawdown_pct']:>7.1f}%"
              f"{(best['probability_edge'] if best['probability_edge'] is not None else float('nan')):>9.2f}"
              f"{row['q_value']:>7.2f}")
    for row in holdout_rows:
        check = row.get("holdout")
        if check:
            print(f"Holdout {row['name']}: {check['family']} {check['strategy_eur']:.2f} € gegen "
                  f"Passiv {check['passive_eur']:.2f} €, DD {check['max_drawdown_pct']:.1f} %, "
                  f"P {check['probability_edge']}, bestanden={check['passed']}")
    if rotation:
        print(f"\nRotation: {rotation['periods']} Perioden à {rotation['period_days']} Tage "
              f"({rotation['years']} Jahre), {rotation['total_pct']:+.2f} %, "
              f"CAGR {rotation['cagr_pct']:+.2f} %, DD {rotation['max_drawdown_pct']:.1f} %, "
              f"P(positiv) {rotation['probability_positive']}")
    print(f"\nBericht: {directory / 'world-latest.json'} ({report['duration_s']} s)")


if __name__ == "__main__":
    main()
