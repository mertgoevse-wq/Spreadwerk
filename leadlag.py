"""Session lead-lag with a lag scan and a net-of-cost trading rule.

Yesterday's US close is public before Europe and Asia open.  The question is not
whether the *gap* is predictable — it usually is — but whether an order at the
open earns anything after the gap and after costs.  This module therefore
measures both, for lag 0 (the immediately previous session) and lag 1 (one
session older).

The rule fits its slope on the first 60 % and applies the sign to the last 40 %
only.  Position changes pay half of a round trip; a daily in-and-out pays the
full round trip.  Nothing here is an order.
"""
from __future__ import annotations

import math
from bisect import bisect_left
from statistics import NormalDist, fmean

from probability import benjamini_hochberg, block_bootstrap_probability

TRAIN_SHARE = 0.60
MIN_SAMPLES = 200
ALPHA = 0.10


def _map(bars, kind):
    out = {}
    for index in range(1, len(bars)):
        previous, current = bars[index - 1].close, bars[index]
        if previous <= 0:
            continue
        if kind == "gap":
            value = current.open / previous - 1
        elif kind == "intraday":
            value = current.close / current.open - 1 if current.open > 0 else None
        else:
            value = current.close / previous - 1
        if value is not None and math.isfinite(value):
            out[current.start] = value
    return out


def pairs_at_lag(target_bars, predictor_bars, *, lag=0, target="intraday"):
    """Pair each target bar with a predictor bar older by ``lag`` sessions."""
    target_returns = _map(target_bars, target)
    predictor_returns = _map(predictor_bars, "return")
    days = sorted(predictor_returns)
    out = []
    for day in sorted(target_returns):
        index = bisect_left(days, day) - 1 - max(0, int(lag))
        if index >= 0:
            out.append((target_returns[day], predictor_returns[days[index]]))
    return out


def _ols(pairs):
    left = [row[0] for row in pairs]
    right = [row[1] for row in pairs]
    mean_left, mean_right = fmean(left), fmean(right)
    variance = sum((value - mean_right) ** 2 for value in right)
    if variance <= 0:
        return 0.0
    return sum((a - mean_left) * (b - mean_right) for a, b in pairs) / variance


def _correlation(pairs):
    left = [row[0] for row in pairs]
    right = [row[1] for row in pairs]
    mean_left, mean_right = fmean(left), fmean(right)
    covariance = sum((a - mean_left) * (b - mean_right) for a, b in pairs)
    deviation = math.sqrt(sum((a - mean_left) ** 2 for a in left)
                          * sum((b - mean_right) ** 2 for b in right))
    return covariance / deviation if deviation > 0 else None


def _tstat(values):
    if len(values) < 3:
        return None
    mean = fmean(values)
    deviation = math.sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1))
    return mean / (deviation / math.sqrt(len(values))) if deviation > 0 else None


def _p_value(tstat, samples):
    if tstat is None or samples < 4:
        return 1.0
    return max(0.0, min(1.0, 2 * (1 - NormalDist().cdf(abs(tstat)))))


def tradable_rule(pairs, *, train_share=TRAIN_SHARE, cost_bps=0.0):
    """Fit the slope on train, trade its sign on test, net of turnover cost."""
    if len(pairs) < MIN_SAMPLES:
        return None
    cut = max(60, int(len(pairs) * train_share))
    train, test = pairs[:cut], pairs[cut:]
    if len(test) < 40:
        return None
    beta = _ols(train)
    position, previous, net, gross, turnover = 0, 0, [], [], 0.0
    for target, predictor in test:
        position = 1 if beta * predictor > 0 else -1
        change = abs(position - previous)
        cost = change * cost_bps / 2 / 10_000
        turnover += change
        gross.append(position * target)
        net.append(position * target - cost)
        previous = position
    positive = sum(1 for value in gross if value > 0)
    probability = block_bootstrap_probability(net, block=3)
    tstat = _tstat(net)
    return {"samples": len(pairs), "train": len(train), "test": len(test),
            "beta": round(beta, 6),
            "train_correlation": round(_correlation(train) or 0.0, 4),
            "test_correlation": round(_correlation(test) or 0.0, 4),
            "hit_rate": round(positive / len(test), 4),
            "mean_gross_bps": round(fmean(gross) * 10_000, 3),
            "mean_net_bps": round(fmean(net) * 10_000, 3),
            "total_net_pct": round((math.prod(1 + value for value in net) - 1) * 100, 4),
            "turnover_per_day": round(turnover / len(test), 4),
            "cost_bps": round(cost_bps, 2),
            "t_stat": round(tstat, 4) if tstat is not None else None,
            "p_value": round(_p_value(tstat, len(test)), 6),
            "probability_positive": probability,
            "covers_cost": bool(fmean(gross) * 10_000 > cost_bps),
            "evaluated_at_zero_cost": round(fmean(gross) * 10_000, 3)}


def _targeted(bars, symbol, category):
    """The predictor is the session that closes before this market opens."""
    if category in {"Aktien Europa", "Indizes"} and symbol not in {"^GSPC", "^NDX", "^DJI"}:
        return "^GSPC", "US-Close → Europa/Asien"
    if category == "Krypto" and symbol != "BTC-USD":
        return "BTC-USD", "BTC-Close → Alt"
    return None, None


def scan(world, data, *, lags=(0, 1)):
    from execution_reality import execution_costs
    from global_markets import BY_SYMBOL

    rows = []
    for symbol, (bars, _rules) in sorted(data.items()):
        info = BY_SYMBOL.get(symbol)
        if info is None:
            continue
        predictor_symbol, kind = _targeted(bars, symbol, info.category)
        if predictor_symbol is None:
            continue
        predictor = world.series(predictor_symbol)
        if len(predictor) < MIN_SAMPLES:
            continue
        costs = execution_costs(info, bars)
        round_trip = 2 * (costs.fee_bps + costs.slippage_bps)
        for lag in lags:
            gap = _gap_measure(pairs_at_lag(bars, predictor, lag=lag, target="gap"))
            rule = tradable_rule(pairs_at_lag(bars, predictor, lag=lag, target="intraday"),
                                 cost_bps=round_trip)
            if gap is None or rule is None:
                continue
            rows.append({"symbol": symbol, "name": info.name, "category": info.category,
                         "kind": kind, "lag_sessions": lag, "round_trip_bps": round(round_trip, 2),
                         "gap": gap, "rule": rule})
    p_values = [row["rule"]["p_value"] for row in rows]
    correction = benjamini_hochberg(p_values, alpha=ALPHA)
    for index, row in enumerate(rows):
        rule = row["rule"]
        rule["q_value"] = correction["q_values"][index]
        rule["fdr_significant"] = index in correction["rejected"]
        rule["passed"] = bool(rule["fdr_significant"] and rule["hit_rate"] >= 0.53
                              and rule["mean_net_bps"] > 0 and rule["covers_cost"]
                              and rule["test_correlation"] > 0)
    return rows, correction


def _gap_measure(pairs):
    if len(pairs) < MIN_SAMPLES:
        return None
    cut = max(60, int(len(pairs) * TRAIN_SHARE))
    test = pairs[cut:]
    if len(test) < 40:
        return None
    hits = sum(1 for target, predictor in test if (target > 0) == (predictor > 0))
    return {"test": len(test), "hit_rate": round(hits / len(test), 4),
            "test_correlation": round(_correlation(test) or 0.0, 4)}
