"""Probability and calibration helpers for paper research.

The dashboard and the walk-forward report must not turn a single happy fold
into a promotion.  These helpers answer three separate questions with plain
arithmetic: how reliable are the model's probabilities, how likely is a real
edge after costs, and how large may a position be under a capped Kelly rule.

Nothing here places an order or changes the live gate.  A high probability is
evidence about a historical sample, not a promise about the next trade.
"""
from __future__ import annotations

from math import isfinite, log
from random import Random
from statistics import fmean

MIN_SAMPLES = 20


def _pair(value):
    probability, outcome = value
    if isinstance(probability, bool) or isinstance(outcome, bool):
        raise ValueError("Wahrscheinlichkeit und Ergebnis müssen Zahlen sein.")
    probability, outcome = float(probability), float(outcome)
    if not (isfinite(probability) and isfinite(outcome)) or not 0 <= probability <= 1 \
            or outcome not in (0.0, 1.0):
        raise ValueError("Ungültiges Wahrscheinlichkeits- oder Ergebnispaar.")
    return probability, outcome


def brier_score(pairs):
    """Mean squared error of predicted probabilities (lower is better)."""
    rows = [_pair(pair) for pair in pairs]
    if not rows:
        return None
    return round(sum((probability - outcome) ** 2 for probability, outcome in rows) / len(rows), 6)


def log_loss(pairs, *, epsilon=1e-9):
    """Binary cross-entropy with clipping so a single miss stays finite."""
    rows = [_pair(pair) for pair in pairs]
    if not rows:
        return None
    total = 0.0
    for probability, outcome in rows:
        clipped = min(1 - epsilon, max(epsilon, probability))
        total -= outcome * log(clipped) + (1 - outcome) * log(1 - clipped)
    return round(total / len(rows), 6)


def reliability(pairs, *, bins=5):
    """Observed frequency against predicted probability in equal-width bins."""
    if not isinstance(bins, int) or bins < 2:
        raise ValueError("Mindestens zwei Bins.")
    rows = [_pair(pair) for pair in pairs]
    out = []
    for index in range(bins):
        low, high = index / bins, (index + 1) / bins
        bucket = [(probability, outcome) for probability, outcome in rows
                  if low <= probability < high or (index == bins - 1 and probability == 1.0)]
        if not bucket:
            continue
        predicted = fmean(probability for probability, _ in bucket)
        observed = fmean(outcome for _, outcome in bucket)
        out.append({"bin": f"{low:.1f}-{high:.1f}", "count": len(bucket),
                    "predicted": round(predicted, 4), "observed": round(observed, 4),
                    "gap": round(observed - predicted, 4)})
    return out


def expected_calibration_error(pairs, *, bins=5):
    rows = [_pair(pair) for pair in pairs]
    if not rows:
        return None
    parts = reliability(rows, bins=bins)
    return round(sum(abs(part["gap"]) * part["count"] for part in parts) / len(rows), 6)


def fit_temperature(rows, *, samples=40):
    """Grid-search one temperature that minimises log loss on held-out rows.

    ``rows`` are ``(probability, outcome)`` pairs of a binary classifier.  A
    temperature above one softens over-confident probabilities, below one
    sharpens under-confident ones.  Fitting on the same rows that are reported
    would be circular, so callers pass their validation window only.
    """
    pairs = [_pair(pair) for pair in rows]
    if len(pairs) < MIN_SAMPLES or not isinstance(samples, int) or samples < 5:
        return {"temperature": 1.0, "log_loss": log_loss(pairs), "rows": len(pairs),
                "reason": "Zu wenige Beispiele für eine Kalibrierung."}
    best = None
    for step in range(samples + 1):
        temperature = 0.25 + step * (4.0 - 0.25) / samples
        transformed = []
        for probability, outcome in pairs:
            logit = log(min(1 - 1e-9, max(1e-9, probability))
                        / min(1 - 1e-9, max(1e-9, 1 - probability)))
            scaled = 1 / (1 + 2.718281828459045 ** (-logit / temperature))
            transformed.append((scaled, outcome))
        score = log_loss(transformed)
        if best is None or score < best[0]:
            best = score, temperature
    return {"temperature": round(best[1], 4), "log_loss": best[0], "rows": len(pairs)}


def apply_temperature(probability, temperature):
    probability = float(probability)
    temperature = float(temperature)
    if not (isfinite(probability) and isfinite(temperature)) or temperature <= 0 \
            or not 0 <= probability <= 1:
        raise ValueError("Ungültige Wahrscheinlichkeit oder Temperatur.")
    logit = log(min(1 - 1e-12, max(1e-12, probability))
                / min(1 - 1e-12, max(1e-12, 1 - probability)))
    return round(1 / (1 + 2.718281828459045 ** (-logit / temperature)), 6)


def mean(values):
    clean = [float(value) for value in values if isinstance(value, (int, float))
             and not isinstance(value, bool) and isfinite(float(value))]
    return fmean(clean) if clean else None


def block_bootstrap_probability(returns, *, block=5, samples=2000, seed=7):
    """P(mean return > 0) under a moving-block bootstrap.

    Blocks keep short-range dependence (trends, volatility clusters) instead of
    pretending every day is independent.  With fewer than :data:`MIN_SAMPLES`
    observations the result is ``None`` rather than a confident number.
    """
    clean = [float(value) for value in returns if isinstance(value, (int, float))
             and not isinstance(value, bool) and isfinite(float(value))]
    if len(clean) < MIN_SAMPLES:
        return None
    block = max(2, min(int(block), len(clean) // 4))
    random = Random(seed)
    starts = len(clean) - block + 1
    means = []
    for _ in range(int(samples)):
        picked = []
        while len(picked) < len(clean):
            start = random.randrange(starts)
            picked.extend(clean[start:start + block])
        means.append(fmean(picked[:len(clean)]))
    positive = sum(1 for value in means if value > 0)
    return round(positive / len(means), 4)


def paired_edge_probability(strategy, benchmark, *, block=5, samples=2000, seed=7):
    """P(strategy mean > benchmark mean) with paired block resampling."""
    if len(strategy) != len(benchmark) or len(strategy) < MIN_SAMPLES:
        return None
    differences = []
    for left, right in zip(strategy, benchmark):
        try:
            differences.append(float(left) - float(right))
        except (TypeError, ValueError):
            return None
    return block_bootstrap_probability(differences, block=block, samples=samples, seed=seed)


def benjamini_hochberg(p_values, *, alpha=0.05):
    """False-discovery control for many strategy tests at once.

    Scanning dozens of markets and a dozen families guarantees some lucky
    p-values.  The q-value is the smallest false-discovery rate at which a
    result would still be called significant, so a search cannot promote its
    best-looking accident.
    """
    if not 0 < float(alpha) < 1:
        raise ValueError("Alpha muss zwischen 0 und 1 liegen.")
    values = []
    for index, value in enumerate(p_values):
        number = float(value)
        if isfinite(number):
            values.append((index, min(1.0, max(0.0, number))))
    total = len(values)
    if not total:
        return {"alpha": float(alpha), "tests": 0, "rejected": [], "q_values": []}
    ordered = sorted(values, key=lambda item: item[1])
    q_values = [1.0] * len(p_values)
    running = 1.0
    for rank in range(total, 0, -1):
        index, p_value = ordered[rank - 1]
        running = min(running, p_value * total / rank)
        q_values[index] = round(min(1.0, running), 6)
    rejected = [index for index, value in enumerate(q_values) if value <= alpha]
    return {"alpha": float(alpha), "tests": total, "rejected": rejected,
            "q_values": q_values}


def expected_value(probability, win_eur, loss_eur):
    """Expected euro result of a binary bet, costs included by the caller."""
    probability, win_eur, loss_eur = float(probability), float(win_eur), float(loss_eur)
    if not all(isfinite(value) for value in (probability, win_eur, loss_eur)) \
            or not 0 <= probability <= 1 or loss_eur < 0:
        raise ValueError("Ungültige Erwartungswert-Parameter.")
    return round(probability * win_eur - (1 - probability) * loss_eur, 6)


def kelly_fraction(probability, payoff_ratio, *, cap=0.25):
    """Capped Kelly share of capital; zero without a positive edge."""
    probability, payoff_ratio = float(probability), float(payoff_ratio)
    if not all(isfinite(value) for value in (probability, payoff_ratio)) \
            or not 0 <= probability <= 1 or payoff_ratio <= 0:
        raise ValueError("Ungültige Kelly-Parameter.")
    edge = probability * payoff_ratio - (1 - probability)
    if edge <= 0:
        return 0.0
    return round(min(float(cap), edge / payoff_ratio), 6)


def summarize(returns, *, block=5, samples=2000, seed=7):
    """Compact evidence block for one policy's daily net returns."""
    clean = [float(value) for value in returns if isinstance(value, (int, float))
             and not isinstance(value, bool) and isfinite(float(value))]
    probability = block_bootstrap_probability(clean, block=block, samples=samples, seed=seed)
    compounded = 1.0
    for value in clean:
        compounded *= 1 + value
    return {"samples": len(clean),
            "mean_daily_pct": round(mean(clean) * 100, 5) if clean else None,
            "total_pct": round((compounded - 1) * 100, 4) if clean else None,
            "probability_positive": probability,
            "sufficient": probability is not None}
