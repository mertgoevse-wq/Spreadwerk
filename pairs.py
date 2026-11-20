"""Engle-Granger cointegration gate for the relative-value pair strategy.

The test is deliberately small and dependency-free: OLS on log prices, an AR(1)
t-statistic on the residual and a fixed 5 % critical value. That is an
approximation, not a full MacKinnon table, so the module reports the statistic
and the threshold it used instead of pretending to a p-value.
"""
from __future__ import annotations

import math

from strategies import pair_signals

# Engle-Granger residual critical values (constant, no trend), not the plain
# Dickey-Fuller values: a spurious regression of two smooth trends is otherwise
# accepted far too often.
CRITICAL_5PCT = -3.37
CRITICAL_1PCT = -3.96
MAX_HALF_LIFE = 20.0


def _series(values, name):
    if not isinstance(values, (list, tuple)) or len(values) < 30:
        raise ValueError(f"{name} benötigt mindestens 30 Werte.")
    out = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise ValueError(f"{name} enthält einen ungültigen Wert.")
        if float(value) <= 0:
            raise ValueError(f"{name} muss positive Preise enthalten.")
        out.append(float(value))
    return out


def ols(y, x):
    """Return ``(alpha, beta)`` for ``y = alpha + beta * x``."""
    n = len(x)
    mean_x, mean_y = sum(x) / n, sum(y) / n
    variance = sum((value - mean_x) ** 2 for value in x)
    if variance == 0:
        raise ValueError("Regressor ist konstant.")
    beta = sum((a - mean_x) * (b - mean_y) for a, b in zip(x, y)) / variance
    return mean_y - beta * mean_x, beta


def adf_tstat(series):
    """AR(1) t-statistic of ``dy_t = a + rho * y_{t-1}``."""
    if len(series) < 20:
        raise ValueError("ADF-Näherung benötigt mindestens 20 Werte.")
    y = list(series[:-1])
    dy = [series[i + 1] - series[i] for i in range(len(series) - 1)]
    alpha, rho = ols(dy, y)
    residuals = [d - (alpha + rho * level) for d, level in zip(dy, y)]
    dof = len(dy) - 2
    if dof <= 0:
        raise ValueError("Zu wenige Freiheitsgrade.")
    sigma2 = sum(residual * residual for residual in residuals) / dof
    mean_y = sum(y) / len(y)
    sxx = sum((value - mean_y) ** 2 for value in y)
    if sxx == 0 or sigma2 == 0:
        raise ValueError("Reihe ist konstant.")
    return rho / math.sqrt(sigma2 / sxx)


def engle_granger(first, second, *, max_half_life=MAX_HALF_LIFE):
    """Cointegration test on log prices with two independent conditions.

    The ADF statistic alone accepts two smooth, unrelated trends too easily, so
    the spread must also revert with a usable half-life. That is stricter than
    the textbook test and is reported explicitly instead of hidden.
    """
    a = _series(first, "Erste Reihe")
    b = _series(second, "Zweite Reihe")
    if len(a) != len(b):
        raise ValueError("Beide Reihen müssen gleich lang sein.")
    log_a = [math.log(value) for value in a]
    log_b = [math.log(value) for value in b]
    alpha, beta = ols(log_a, log_b)
    spread = [x - (alpha + beta * y) for x, y in zip(log_a, log_b)]
    statistic = adf_tstat(spread)
    half_life = half_life_bars(spread)
    stationary = statistic < CRITICAL_5PCT
    fast = half_life is not None and half_life <= max_half_life
    return {
        "alpha": round(alpha, 8), "beta": round(beta, 6),
        "adf_t": round(statistic, 4), "critical_5pct": CRITICAL_5PCT,
        "half_life": half_life, "max_half_life": max_half_life,
        "stationary": stationary, "half_life_ok": fast,
        "cointegrated": stationary and fast,
        "strong": statistic < CRITICAL_1PCT and fast,
        "spread": spread, "paper_only": True,
    }


def cointegrated_pair_signals(first_bars, second_bars, *, window=30, entry=1.5, max_half_life=60):
    """Only trade a pair whose spread passes the cointegration gate."""
    if len(first_bars) != len(second_bars):
        raise ValueError("Paarreihen müssen gleich lang sein.")
    test = engle_granger([bar.close for bar in first_bars], [bar.close for bar in second_bars])
    if not test["stationary"]:
        return {"tradable": False, "signals": {}, "test": test,
                "reason": "Spread ist auf dem 5-%-Niveau nicht stationär."}
    if not test["half_life_ok"]:
        return {"tradable": False, "signals": {}, "test": test,
                "half_life": test["half_life"],
                "reason": f"Half-Life {test['half_life']} über {max_half_life} Bars."}
    return {"tradable": True, "signals": pair_signals(first_bars, second_bars, window=window, entry=entry),
            "test": test, "half_life": test["half_life"], "reason": ""}


def half_life_bars(spread):
    """Mean-reversion half-life from an AR(1) fit, or ``None`` if not mean-reverting."""
    if len(spread) < 10:
        return None
    lagged, changes = list(spread[:-1]), [spread[i + 1] - spread[i] for i in range(len(spread) - 1)]
    try:
        alpha, rho = ols(changes, lagged)
    except ValueError:
        return None
    if rho >= 0:
        return None
    return round(-math.log(2) / math.log(1 + rho), 2)
