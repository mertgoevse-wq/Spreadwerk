"""Chronological walk-forward evaluation across strategy families.

Each fold is a disjoint, later window. Signals are computed causally on the full
series, but a fold only trades its own bars, so no future information leaks into
an earlier window. Every family pays identical fees and slippage, every fold
runs a base and a doubled-cost stress case, and nothing is marked profitable
without a positive triple-barrier label sample.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite

from model_features import BUY
from model_portfolio import Risk, replay
from strategies import SIGNALS, SPECS
from strategy_risk import correlation_gate, kill_line
from strategy_validation import neighbor_test, triple_barrier

TARGET_BPS = 300
STOP_BPS = 150
MAX_BARS = 20
MIN_TRADES = 3
# No exchange minimums: walk-forward compares strategy families on one series.
RULES = {"step": 1e-8, "min_base": 0.0, "min_quote": 0.0}


@dataclass(frozen=True)
class Costs:
    fee_bps: float = 10.0
    slippage_bps: float = 5.0

    def stressed(self):
        return Costs(max(20.0, 2 * self.fee_bps), max(20.0, 2 * self.slippage_bps))


def _price(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(float(value)) or value <= 0:
        raise ValueError(f"{name} muss positiv und endlich sein.")
    return float(value)


def simulate(bars, signals, first, last, costs, *, initial=25.0):
    """Fold simulation delegated to the shared portfolio engine."""
    if not 0 < first <= last < len(bars):
        raise ValueError("Ungültiges Fenster.")
    for index in range(first, last + 1):
        _price(bars[index].open, "Open")
        _price(bars[index].close, "Close")
    result = replay(
        bars, signals, first, last, RULES,
        Risk(fee_bps=costs.fee_bps, slippage_bps=costs.slippage_bps,
             max_position=1.0, close_stop=1.0, drawdown_limit=1.0),
        initial=float(initial),
    )
    closed = result["wins"] + result["losses"]
    return {"ending_eur": round(result["ending_eur"], 6),
            "return_pct": round((result["ending_eur"] / initial - 1) * 100, 4),
            "max_drawdown_pct": round(result["max_drawdown_pct"], 4),
            "round_trips": result["round_trips"],
            "win_rate_pct": round(100 * result["wins"] / closed, 2) if closed else 0.0,
            "open_position": result["open_position"]}


def barrier_sample(bars, signals, first, last):
    """Triple-barrier labels for every entry signal inside the fold."""
    labels = []
    for index in signals:
        if not first <= index <= last:
            continue
        entry = _price(bars[index].open, "Open")
        if index + 1 >= len(bars):
            continue
        horizon = min(MAX_BARS, len(bars) - index - 1)
        if horizon < 1:
            continue
        window = bars[index + 1:index + 1 + horizon]
        label, held = triple_barrier(
            entry,
            [bar.high for bar in window],
            [bar.low for bar in window],
            [bar.close for bar in window],
            target_bps=TARGET_BPS, stop_bps=STOP_BPS, max_bars=horizon,
        )
        labels.append({"index": index, "label": label, "bars": held})
    successes = sum(1 for row in labels if row["label"] == BUY)
    return {"entries": len(labels), "targets": successes,
            "hit_rate_pct": round(100 * successes / len(labels), 2) if labels else 0.0}


def _windows(length, warmup, folds):
    usable = length - warmup
    if usable < folds * 30:
        raise ValueError("Zu wenige Kerzen für die gewünschte Faltzahl.")
    size = usable // folds
    return [(warmup + index * size, warmup + (index + 1) * size - 1) for index in range(folds)]


def evaluate_family(bars, family, *, folds=3, warmup=80, costs=None):
    if family not in SIGNALS or family not in SPECS:
        raise ValueError("Unbekannte Strategiefamilie.")
    if len(bars) < warmup + folds * 30:
        raise ValueError("Zu wenige Kerzen für Walk-Forward.")
    costs = costs or Costs()
    signals = SIGNALS[family](bars)
    windows = _windows(len(bars), warmup, folds)
    outcomes, fold_returns = [], []
    for first, last in windows:
        base = simulate(bars, signals, first, last, costs)
        stress = simulate(bars, signals, first, last, costs.stressed())
        passive = simulate(bars, {first: "BUY"}, first, last, costs)
        barriers = barrier_sample(bars, signals, first, last)
        fold_returns.append(base["return_pct"])
        outcomes.append({
            "from": first, "to": last, "base": base, "stress": stress,
            "passive_ending_eur": passive["ending_eur"],
            "over_passive_eur": round(base["ending_eur"] - passive["ending_eur"], 6),
            "barriers": {key: barriers[key] for key in ("entries", "targets", "hit_rate_pct")},
        })
    positives = sum(1 for row in outcomes if row["base"]["ending_eur"] > 25)
    beats = sum(1 for row in outcomes if row["over_passive_eur"] > 0)
    barrier_hits = sum(row["barriers"]["targets"] for row in outcomes)
    barrier_entries = sum(row["barriers"]["entries"] for row in outcomes)
    neighbor = neighbor_test(
        sum(row["base"]["return_pct"] for row in outcomes) / len(outcomes),
        [sum(row["stress"]["return_pct"] for row in outcomes) / len(outcomes),
         sum((row["base"]["ending_eur"] - row["passive_ending_eur"]) for row in outcomes)],
    )
    max_dd = max(row["base"]["max_drawdown_pct"] for row in outcomes)
    limit = kill_line(max_dd)
    qualified = (positives == len(outcomes) and beats == len(outcomes)
                 and barrier_entries >= MIN_TRADES and barrier_hits > 0
                 and max_dd < limit and neighbor["passed"])
    return {
        "family": family, "folds": outcomes, "fold_returns": fold_returns,
        "positive_folds": positives, "beats_passive_folds": beats,
        "barrier_entries": barrier_entries, "barrier_targets": barrier_hits,
        "kill_line_pct": limit, "max_drawdown_pct": max_dd,
        "neighbor": neighbor, "qualified": qualified,
    }


def evaluate_market(symbol, bars, *, families=None, folds=3, warmup=80, costs=None):
    """Evaluate every requested family and apply the correlation gate."""
    names = list(families or SIGNALS)
    results, returns = [], {}
    for family in names:
        try:
            result = evaluate_family(bars, family, folds=folds, warmup=warmup, costs=costs)
        except (ValueError, KeyError, AttributeError) as exc:
            results.append({"family": family, "qualified": False, "reason": str(exc)[:160]})
            continue
        results.append(result)
        returns[family] = result["fold_returns"]
    gate = correlation_gate(returns) if len(returns) >= 2 else {"accepted": list(returns),
                                                                "rejected": [], "limit": 0.6}
    accepted = set(gate["accepted"])
    for result in results:
        if "family" in result:
            result["correlation_accepted"] = result["family"] in accepted
            result["qualified"] = bool(result.get("qualified")) and result["family"] in accepted
    return {"symbol": symbol, "bars": len(bars), "folds": folds,
            "families": results, "correlation": gate,
            "qualified": [row["family"] for row in results if row.get("qualified")],
            "paper_only": True, "orders": 0}
