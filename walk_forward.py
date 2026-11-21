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


def simulate(bars, signals, first, last, costs, *, initial=25.0, rules=RULES, equity=None):
    """Fold simulation delegated to the shared portfolio engine."""
    if not 0 < first <= last < len(bars):
        raise ValueError("Ungültiges Fenster.")
    for index in range(first, last + 1):
        _price(bars[index].open, "Open")
        _price(bars[index].close, "Close")
    result = replay(
        bars, signals, first, last, rules,
        Risk(fee_bps=costs.fee_bps, slippage_bps=costs.slippage_bps,
             max_position=1.0, close_stop=1.0, drawdown_limit=1.0),
        initial=float(initial), equity=equity,
    )
    closed = result["round_trips"]
    return {"ending_eur": round(result["ending_eur"], 6),
            "return_pct": round((result["ending_eur"] / initial - 1) * 100, 4),
            "max_drawdown_pct": round(result["max_drawdown_pct"], 4),
            "round_trips": result["round_trips"],
            "wins": result["wins"],
            "min_size_rejected": result["min_size_rejected"],
            "win_rate_pct": round(100 * result["wins"] / closed, 2) if closed else 0.0,
            "open_position": result["open_position"]}


def barrier_sample(bars, signals, first, last):
    """Triple-barrier labels for every entry signal inside the fold."""
    labels = []
    for index, action in signals.items():
        if action != BUY or not first <= index <= last - MAX_BARS:
            continue
        entry = _price(bars[index].open, "Open")
        window = bars[index + 1:index + 1 + MAX_BARS]
        label, held = triple_barrier(
            entry,
            [bar.high for bar in window],
            [bar.low for bar in window],
            [bar.close for bar in window],
            target_bps=TARGET_BPS, stop_bps=STOP_BPS, max_bars=MAX_BARS,
        )
        labels.append({"index": index, "label": label, "bars": held})
    # ``triple_barrier`` returns the strings "BUY"/"SELL"/"HOLD"; the signal
    # constants are integers, so comparing them here silently counted zero hits.
    successes = sum(1 for row in labels if row["label"] == "BUY")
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


def evaluate_basket(markets, *, budget, cutoff, end, interval=86400, calibration=120,
                    costs=Costs(25, 10)):
    """Select on earlier bars, then test fixed EUR sleeves on one later interval."""
    budget = round(_price(budget, "Budget"), 2)
    if budget <= 0 or calibration < 60 or interval <= 0 or end <= cutoff or (end - cutoff) % interval:
        raise ValueError("Ungültiger Testzeitraum.")
    first = 80
    split = first + calibration // 2
    start = cutoff - (first + calibration) * interval
    selection_grid = range(start, cutoff, interval)
    holdout_grid = range(cutoff, end, interval)
    families = ("momentum", "mean_reversion", "breakout", "rsi_reversion",
                "rsi_trend", "bollinger", "macd", "supertrend",
                "dual_momentum", "squeeze_breakout")
    selected = {}
    missing_calibration = []
    stress_costs = costs.stressed()
    for market, (bars, rules) in sorted(markets.items()):
        by_start = {bar.start: bar for bar in bars if bar.end == bar.start + interval}
        if any(ts not in by_start for ts in selection_grid):
            missing_calibration.append(market)
            continue
        past = [by_start[ts] for ts in selection_grid]
        scores = []
        for name in families:
            signals = SIGNALS[name](past)
            earlier = simulate(past, signals, first, split - 1, costs, initial=budget, rules=rules)
            later = simulate(past, signals, split, len(past) - 1, stress_costs, initial=budget, rules=rules)
            passive = simulate(past, {split: BUY}, split, len(past) - 1, stress_costs,
                               initial=budget, rules=rules)
            if (earlier["ending_eur"] > budget and later["ending_eur"] > max(budget, passive["ending_eur"])
                    and earlier["round_trips"] + later["round_trips"] >= MIN_TRADES):
                scores.append((min(earlier["return_pct"], later["return_pct"]), name))
        if scores:
            score, family = max(scores)
            selected[market] = (score, family, rules, past, by_start)

    # Keep 20% cash and cap each coin at 10%. Round down so the budget cannot overflow.
    funded = []
    largest_minimum = 0.0
    ticket = 0.0
    for market, (_, family, rules, past, by_start) in sorted(
            selected.items(), key=lambda item: (-item[1][0], item[0])):
        required = max(largest_minimum, float(rules["min_quote"])
                       * (1 + stress_costs.fee_bps / 10000) * (1 + stress_costs.slippage_bps / 10000))
        proposed = int(min(budget * 10, budget * 80 / (len(funded) + 1))) / 100
        if proposed > 0 and proposed >= required:
            largest_minimum = required
            ticket = proposed
            funded.append((market, family, rules, past, by_start))
    allocations = []
    idle_cash = budget
    by_case = {case: [] for case in ("base", "stress", "passive")}
    missing_holdout = []
    for market, family, rules, past, by_start in funded:
        allocations.append({"market": market, "family": family, "amount_eur": ticket})
        idle_cash -= ticket
        if any(ts not in by_start for ts in holdout_grid):
            missing_holdout.append(market)
            continue
        bars = past + [by_start[ts] for ts in holdout_grid]
        signals = SIGNALS[family](bars)
        for case, actions, fees in (("base", signals, costs), ("stress", signals, stress_costs),
                                    ("passive", {len(past): BUY}, costs)):
            series = []
            metrics = simulate(bars, actions, len(past), len(bars) - 1, fees, initial=ticket,
                               rules=rules, equity=series)
            by_case[case].append((metrics, series))

    outcomes = {}
    if not missing_holdout:
        for case, sleeves in by_case.items():
            ending = budget
            peak = budget
            drawdown = 0.0
            for marks in zip(*(series for _, series in sleeves)):
                ending = idle_cash + sum(marks)
                peak = max(ending, peak)
                drawdown = max(drawdown, 1 - ending / peak)
            outcomes[case] = {
                "ending_eur": round(ending, 4), "net_eur": round(ending - budget, 4),
                "max_drawdown_pct": round(drawdown * 100, 4),
                "round_trips": sum(metrics["round_trips"] for metrics, _ in sleeves),
                "wins": sum(metrics["wins"] for metrics, _ in sleeves),
                "min_size_rejected": sum(metrics["min_size_rejected"] for metrics, _ in sleeves),
            }
    return {"paper_only": True, "budget_eur": budget, "cash_eur": round(idle_cash, 2),
            "costs": vars(costs), "stress_costs": vars(stress_costs),
            "from": cutoff, "to_exclusive": end, "scanned": len(markets),
            "selected": len(selected), "allocations": allocations, "outcomes": outcomes,
            "missing_calibration": missing_calibration, "missing_holdout": missing_holdout}
