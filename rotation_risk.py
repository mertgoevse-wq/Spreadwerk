"""Pre-registered risk-managed rotation: volatility target and drawdown stop.

This is a *separate* hypothesis from the plain rotation.  The parameters were
fixed before the first run and are hashed in :data:`PREREGISTRATION`; there is
no sweep over them.  The same cost ladder, equal-weight benchmark and holdout
as :mod:`rotation_review` are used.

Rules
-----
* Rank by 120-day momentum, hold the top five above their 200-day average,
  rebalance every 21 trading days.
* Target 15 % annualised volatility from the trailing 63 daily returns of the
  selected basket.  Exposure is capped at 1.0 (no leverage).
* If the strategy's own drawdown from its peak exceeds 15 % at a rebalance,
  move to cash for two rebalance periods.  At the end of the cooldown the peak
  is reset to the then-current equity and the volatility target resumes.
* Pay costs on name turnover and on every exposure change.

The signal and the volatility estimate use closes through the rebalance day;
the basket return starts at the next open.  Nothing here is an order.
"""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from math import sqrt
from pathlib import Path
from statistics import fmean, pstdev

from rotation_review import (_metrics, _period_growth, _price_index, _ranked,
                             _subset_metrics, _slice, DEFAULT_LOOKBACK,
                             DEFAULT_REBALANCE, DEFAULT_TOP, HOLDOUT_SHARE,
                             WARMUP, COST_LADDER)

PREREGISTERED_AT = "2026-11-21T21:15:00+00:00"
VOL_TARGET = 0.15
VOL_WINDOW = 63
DRAWDOWN_LIMIT = 0.15
COOLDOWN_PERIODS = 2
PREREGISTRATION = {
    "id": "rotation-risk-vol-dd-v1",
    "registered_at": PREREGISTERED_AT,
    "hypothesis": ("Volatilitätsziel und Drawdown-Stopp senken den Pfad-Drawdown "
                   "der Rotation, ohne den Überschuss gegen Gleichgewichtung "
                   "nach Kosten zu zerstören."),
    "parameters": {
        "top": DEFAULT_TOP, "lookback": DEFAULT_LOOKBACK,
        "rebalance_days": DEFAULT_REBALANCE, "vol_target": VOL_TARGET,
        "vol_window": VOL_WINDOW, "drawdown_limit": DRAWDOWN_LIMIT,
        "cooldown_periods": COOLDOWN_PERIODS, "holdout_share": HOLDOUT_SHARE,
        "cost_ladder_bps": list(COST_LADDER), "leverage": False,
    },
    "primary_endpoint": ("Überschuss gegen Gleichgewichtung bei 20 bp > 0 und "
                         "Holdout-Überschuss > 0, bei Drawdown < 25 %"),
    "secondary_endpoints": ["positiv bei 10/30 bp", "positiv bei 60 bp"],
    "no_parameter_sweep": True,
    "promotion_allowed": False,
}
PREREGISTRATION_HASH = hashlib.sha256(
    json.dumps(PREREGISTRATION, sort_keys=True, separators=(",", ":")).encode("utf-8")
).hexdigest()


def _basket_vol(series, index_by_day, symbols, day, *, window=VOL_WINDOW):
    """Annualised equal-weight volatility of the selected basket."""
    columns = []
    for symbol in symbols:
        bars = series[symbol]
        position = index_by_day[symbol].get(day)
        if position is None or position < window:
            return None
        columns.append([bars[index].close / bars[index - 1].close - 1
                        for index in range(position - window + 1, position + 1)])
    if not columns:
        return None
    daily = [fmean(values) for values in zip(*columns)]
    return pstdev(daily) * sqrt(252) if len(daily) > 2 else None


def risk_path(data, *, top=DEFAULT_TOP, lookback=DEFAULT_LOOKBACK,
              rebalance=DEFAULT_REBALANCE, cost_bps=10.0,
              vol_target=VOL_TARGET, vol_window=VOL_WINDOW,
              drawdown_limit=DRAWDOWN_LIMIT, cooldown=COOLDOWN_PERIODS,
              start_fraction=0.0, end_fraction=1.0):
    """One pre-registered risk-managed path and its equal-weight reference."""
    series = {symbol: bars for symbol, (bars, _rules) in data.items()
              if len(bars) > WARMUP + rebalance}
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

    equity, benchmark_equity = 1.0, 1.0
    peak = 1.0
    returns, benchmark_returns, rows = [], [], []
    previous = set()
    # Start in cash.  Treating the first target as a change from 1.0 charged
    # a phantom exposure cost (or, worse, hid the initial entry cost).
    previous_exposure = 0.0
    stop_until = -1
    for point in points:
        day = starts[point]
        end_day = starts[min(point + rebalance, len(starts) - 1)]
        ranked = _ranked(series, index_by_day, day, lookback)
        chosen = [symbol for _score, symbol in ranked[:top]]
        benchmark_symbols = [symbol for _score, symbol in ranked]
        universe = set(chosen) | previous
        turnover = (len(set(chosen).symmetric_difference(previous)) / max(1, 2 * len(universe))
                    if universe else 0.0)
        growth = _period_growth(series, index_by_day, chosen, day, end_day)
        basket_return = (fmean(growth) - 1) if growth else 0.0
        bench_growth = _period_growth(series, index_by_day, benchmark_symbols, day, end_day)
        benchmark_period = (fmean(bench_growth) - 1) if bench_growth else 0.0

        if stop_until >= 0 and point >= stop_until:
            # The cooldown is over.  Reset the peak so the old drawdown cannot
            # immediately trigger a second stop.
            peak = equity
            stop_until = -1
        drawdown_before = 1 - equity / peak if peak > 0 else 0.0
        vol = None
        if point < stop_until:
            target = 0.0
        else:
            vol = _basket_vol(series, index_by_day, chosen, day, window=vol_window)
            target = min(1.0, vol_target / vol) if vol and vol > 0 else 1.0
            if drawdown_before > drawdown_limit:
                target = 0.0
                stop_until = point + cooldown
        exposure_change = abs(target - previous_exposure)
        cost = cost_bps / 10_000 * (turnover + exposure_change)
        equity *= 1 - cost
        period = target * basket_return
        equity *= 1 + period
        peak = max(peak, equity)
        returns.append(period)
        benchmark_equity *= 1 + benchmark_period
        benchmark_returns.append(benchmark_period)
        rows.append({
            "day": datetime.fromtimestamp(day, UTC).date().isoformat(),
            "end": datetime.fromtimestamp(end_day, UTC).date().isoformat(),
            "chosen": chosen, "turnover": round(turnover, 4),
            "exposure": round(target, 4), "vol_annual": round(vol, 4) if vol else None,
            "drawdown_before_pct": round(drawdown_before * 100, 4),
            "stopped": bool(point < stop_until),
            "cost_pct": round(cost * 100, 4),
            "period_pct": round(period * 100, 4),
            "equal_weight_pct": round(benchmark_period * 100, 4),
        })
        previous = set(chosen)
        previous_exposure = target
    if len(returns) < 6:
        return None
    first_day = starts[points[0]]
    last_day = starts[min(points[-1] + rebalance, len(starts) - 1)]
    years = (last_day - first_day) / (365.25 * 86_400)
    policy = _metrics(returns, period_days=rebalance)
    benchmark = _metrics(benchmark_returns, period_days=rebalance)
    if policy and years > 0 and equity > 0:
        policy["years"] = round(years, 3)
        policy["cagr_pct"] = round((equity ** (1 / years) - 1) * 100, 4)
        policy["total_pct"] = round((equity - 1) * 100, 4)
    policy["equal_weight"] = benchmark
    policy["excess_vs_equal_weight_pct"] = round(policy["total_pct"]
                                                  - benchmark["total_pct"], 4)
    return {"policy": policy, "rows": rows,
            "average_exposure": round(fmean(row["exposure"] for row in rows), 4),
            "stopped_periods": sum(1 for row in rows if row["stopped"]),
            "universe": {"start": len(_ranked(series, index_by_day, starts[points[0]], lookback)),
                         "end": len(_ranked(series, index_by_day, starts[points[-1]], lookback)),
                         "symbols_with_bars": len(series)}}


def review(data, *, top=DEFAULT_TOP, lookback=DEFAULT_LOOKBACK,
           rebalance=DEFAULT_REBALANCE, baseline=None):
    """Run the fixed ladder and compare the verdict with the plain rotation."""
    base = risk_path(data, top=top, lookback=lookback, rebalance=rebalance,
                     cost_bps=10.0)
    if base is None:
        return {"status": "insufficient_data",
                "reason": "Zu wenige Märkte oder Perioden für die Risikovariante."}
    ladder = {}
    for cost in COST_LADDER:
        path = risk_path(data, top=top, lookback=lookback, rebalance=rebalance,
                         cost_bps=cost)
        ladder[f"{cost:g}bp"] = path["policy"] if path else None
    selection = _subset_metrics(_slice(base["rows"], 0.0, 1 - HOLDOUT_SHARE))
    holdout = _subset_metrics(_slice(base["rows"], 1 - HOLDOUT_SHARE, 1.0))
    stressed = ladder.get("20bp") or {}
    capacity = ((baseline or {}).get("capacity") or {}).get("core_min_eur")
    verdict = {
        "positive_at_1x": (ladder.get("10bp") or {}).get("total_pct", 0) > 0,
        "positive_at_2x": (ladder.get("20bp") or {}).get("total_pct", 0) > 0,
        "positive_at_3x": (ladder.get("30bp") or {}).get("total_pct", 0) > 0,
        "beats_equal_weight_at_2x": (stressed.get("excess_vs_equal_weight_pct") or 0) > 0,
        "holdout_positive": (holdout or {}).get("total_pct", 0) > 0,
        "holdout_beats_equal_weight": (holdout or {}).get("excess_vs_equal_weight_pct") or 0,
        "drawdown_under_25": (stressed.get("max_drawdown_pct") or 100) < 25,
        "capacity_over_100k": bool(capacity and capacity >= 100_000),
    }
    verdict["passes"] = bool(all(value for key, value in verdict.items()
                                 if key != "holdout_beats_equal_weight"))
    baseline_passes = (baseline or {}).get("verdict", {}).get("passes")
    return {
        "status": "ok", "mode": "PAPER_ONLY",
        "preregistration": {"id": PREREGISTRATION["id"],
                            "registered_at": PREREGISTERED_AT,
                            "hash": PREREGISTRATION_HASH,
                            "no_parameter_sweep": True,
                            "promotion_allowed": False},
        "implementation_correction": {
            "what": "Die erste Buchung startet jetzt mit Exposure 0 statt 1.",
            "reason": ("Ein Backtest beginnt in Cash; die alte Start-Exposure 1,0 "
                       "verbuchte die erste Entry-Kostenlast nicht."),
            "scope": "reine Kostenbuchung, keine Parameter-/Endpunktänderung",
            "verdict_effect": ("Die Korrektur macht den Lauf höchstens teurer; sie "
                               "kann das negative Überschussurteil nicht retten."),
        },
        "params": {"top": top, "lookback": lookback, "rebalance_days": rebalance,
                   "vol_target": VOL_TARGET, "vol_window": VOL_WINDOW,
                   "drawdown_limit": DRAWDOWN_LIMIT,
                   "cooldown_periods": COOLDOWN_PERIODS,
                   "holdout_share": HOLDOUT_SHARE},
        "periods": base["policy"]["periods"], "years": base["policy"]["years"],
        "base": base["policy"], "period_returns": [row["period_pct"] / 100
                                                       for row in base["rows"]],
        "cost_ladder": ladder,
        "selection": selection, "holdout": holdout,
        "turnover": round(fmean(row["turnover"] for row in base["rows"]), 4),
        "average_exposure": base["average_exposure"],
        "stopped_periods": base["stopped_periods"],
        "universe": base["universe"],
        "baseline_passes": baseline_passes,
        "changes_failed_verdict": bool(verdict["passes"] and baseline_passes is False),
        "verdict": verdict,
        "note": ("Vorab registrierte Parameter, kein Sweep. Gleiche Entry-/Exit-Regel "
                 "und gleicher Kostenstufenplan wie die Rotation. Der Drawdown-Stopp "
                 "ist pfadabhängig; die Volatilität nutzt nur Vortagsdaten."),
    }


def main():
    import argparse
    import sys

    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from global_markets import WorldMarkets
    from rotation_review import review as baseline_review
    from tools.global_backtest import prepared_dataset

    parser = argparse.ArgumentParser(description="Vorab registrierte Risk-Managed-Rotation")
    parser.add_argument("--data-dir", type=Path, default=root / "data")
    args = parser.parse_args()
    world = WorldMarkets(args.data_dir)
    data = prepared_dataset(world, min_bars=900, execution=True)
    baseline = baseline_review(data)
    payload = review(data, baseline=baseline)
    out = args.data_dir / "backtests" / "rotation-risk.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    if payload["status"] != "ok":
        print(payload["reason"])
        return
    print(f"{payload['periods']} Perioden · {payload['years']} Jahre · "
          f"Exposure {payload['average_exposure']:.1%} · "
          f"Stopps {payload['stopped_periods']}")
    for label, metrics in payload["cost_ladder"].items():
        if metrics:
            print(f"  {label:>5}  {metrics['total_pct']:>10.2f}%  "
                  f"CAGR {metrics['cagr_pct']:>7.2f}%  DD {metrics['max_drawdown_pct']:>6.1f}%  "
                  f"gegen Gleichgewicht {metrics['excess_vs_equal_weight_pct']:>9.2f} pp")
    print(f"  Holdout {payload['holdout']['total_pct']:+.2f}% · "
          f"Baseline bestanden: {payload['baseline_passes']} · "
          f"Variante bestanden: {payload['verdict']['passes']} · "
          f"ändert Urteil: {payload['changes_failed_verdict']}")
    print(f"  Registrierung: {payload['preregistration']['hash'][:16]}…")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
