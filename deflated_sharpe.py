"""Deflated Sharpe ratio for a research programme with many trials.

The best of fifty backtests is not the same evidence as the only backtest ever
run.  This module implements the Bailey/López de Prado deflation: the expected
maximum Sharpe of ``trials`` independent null strategies is subtracted before
the probability that the observed Sharpe is real is computed.

The input is a series of per-period returns.  The output is a probability, not
a promotion: a high value still needs costs, a holdout and a forward test.
"""
from __future__ import annotations

from math import sqrt
from statistics import NormalDist, fmean, pstdev

EULER_GAMMA = 0.5772156649015329
E = 2.718281828459045
MIN_OBSERVATIONS = 20


def _clean(returns):
    return [float(value) for value in returns
            if isinstance(value, (int, float)) and not isinstance(value, bool)
            and value == value and abs(value) != float("inf")]


def sharpe_ratio(returns, *, periods=252):
    """Annualised Sharpe ratio, or ``None`` without enough variation."""
    clean = _clean(returns)
    if len(clean) < MIN_OBSERVATIONS:
        return None
    deviation = pstdev(clean)
    if deviation <= 0:
        return None
    return fmean(clean) / deviation * sqrt(periods)


def expected_max_sharpe(trials, *, sharpe_std):
    """Expected maximum of ``trials`` independent null Sharpe estimates."""
    if not isinstance(trials, int) or trials < 1:
        raise ValueError("Mindestens ein Trial erforderlich.")
    if sharpe_std <= 0:
        raise ValueError("Sharpe-Streuung muss positiv sein.")
    if trials == 1:
        return 0.0
    normal = NormalDist()
    first = normal.inv_cdf(1 - 1 / trials)
    second = normal.inv_cdf(1 - 1 / (trials * E))
    return sharpe_std * ((1 - EULER_GAMMA) * first + EULER_GAMMA * second)


def _moments(values):
    mean = fmean(values)
    second = fmean((value - mean) ** 2 for value in values)
    if second <= 0:
        return 0.0, 0.0
    third = fmean((value - mean) ** 3 for value in values)
    fourth = fmean((value - mean) ** 4 for value in values)
    return third / second ** 1.5, fourth / second ** 2


def deflated_sharpe(returns, trials, *, periods=252):
    """Probability that the observed Sharpe survives ``trials`` null trials."""
    clean = _clean(returns)
    if len(clean) < MIN_OBSERVATIONS:
        return {"status": "insufficient_evidence", "observations": len(clean)}
    deviation = pstdev(clean)
    if deviation <= 0:
        return {"status": "insufficient_evidence", "observations": len(clean)}
    observed = fmean(clean) / deviation
    expected = expected_max_sharpe(trials, sharpe_std=1 / sqrt(len(clean)))
    skew, kurtosis = _moments(clean)
    denominator = 1 - skew * observed + (kurtosis - 1) / 4 * observed ** 2
    if denominator <= 0:
        return {"status": "insufficient_evidence", "observations": len(clean)}
    z_score = (observed - expected) * sqrt(len(clean) - 1) / sqrt(denominator)
    probability = NormalDist().cdf(z_score)
    return {
        "status": "ok", "observations": len(clean), "trials": int(trials),
        "sharpe_annual": round(observed * sqrt(periods), 4),
        "expected_max_sharpe_annual": round(expected * sqrt(periods), 4),
        "skew": round(skew, 4), "kurtosis": round(kurtosis, 4),
        "deflated_probability": round(probability, 6),
        "overfit_probability": round(1 - probability, 6),
        "note": ("Trials sind Research-Tests, keine unabhängigen Märkte; "
                 "die Deflation ist eine Untergrenze der Datenmining-Korrektur."),
    }
