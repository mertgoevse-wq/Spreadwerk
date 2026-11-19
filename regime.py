"""Causal market-regime classifier used to gate live shadow signals.

Concepts taken from the ALPHA-framework course (Nov 2026): trade with the
higher-timeframe trend, size down when volatility expands, and let the regime
decide which strategy family is allowed. Only past/current prices are read.
"""
from __future__ import annotations

from math import isfinite
from statistics import fmean, median


def _returns(prices):
    return [(b / a) - 1 for a, b in zip(prices, prices[1:]) if a > 0 and b > 0]


def _stdev(values):
    if len(values) < 2:
        return 0.0
    mean = fmean(values)
    return (sum((value - mean) ** 2 for value in values) / (len(values) - 1)) ** 0.5


def classify_regime(prices, *, fast=20, slow=60, vol_window=30):
    """Return trend, volatility and a position-size multiplier.

    ``trend`` is ``up``, ``down``, ``range`` or ``unknown`` until enough
    history exists. ``volatility`` compares the latest realised volatility with
    the median of previous windows, so a volatility spike halves new exposure.
    """
    prices = [float(price) for price in prices if isfinite(price) and price > 0]
    if len(prices) < slow + 1:
        return {"trend": "unknown", "volatility": "unknown", "size_multiplier": 0.0,
                "reason": "not enough history"}
    fast_mean = fmean(prices[-fast:])
    slow_mean = fmean(prices[-slow:])
    change = fast_mean / slow_mean - 1
    if change > 0.001:
        trend = "up"
    elif change < -0.001:
        trend = "down"
    else:
        trend = "range"
    returns = _returns(prices[-(slow + vol_window):])
    if len(returns) < vol_window * 2:
        return {"trend": trend, "volatility": "unknown", "size_multiplier": 1.0,
                "reason": "not enough returns"}
    windows = [_stdev(returns[index:index + vol_window])
               for index in range(0, len(returns) - vol_window + 1, vol_window)]
    latest = windows[-1]
    baseline = median(windows[:-1]) if len(windows) > 1 else latest
    if baseline <= 0:
        volatility = "calm"
    elif latest > baseline * 1.5:
        volatility = "high"
    elif latest < baseline * 0.75:
        volatility = "calm"
    else:
        volatility = "normal"
    size = {"calm": 1.0, "normal": 0.75, "high": 0.5}.get(volatility, 0.5)
    return {"trend": trend, "volatility": volatility,
            "size_multiplier": size if trend != "down" else min(size, 0.5),
            "fast_mean": round(fast_mean, 8), "slow_mean": round(slow_mean, 8),
            "vol_ratio": round(latest / baseline, 4) if baseline > 0 else None}


def gate_signal(action, regime, *, allow_counter_trend_buy=False):
    """Block new long entries against a confirmed downtrend."""
    if action == "BUY" and regime.get("trend") == "down" and not allow_counter_trend_buy:
        return "HOLD", "regime_down"
    return action, None
