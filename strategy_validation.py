"""Triple-barrier labels and parameter-neighbour stability tests."""
from __future__ import annotations

from math import isfinite


def triple_barrier(entry, highs, lows, closes, *, target_bps, stop_bps, max_bars):
    """Long-only first-touch label: target, stop, or vertical time barrier.

    Returns ``(label, bars_held)`` where label is ``BUY`` for a target touch,
    ``SELL`` for a stop touch and ``HOLD`` for the time barrier.
    """
    if not isfinite(entry) or entry <= 0:
        raise ValueError("Einstiegspreis muss positiv und endlich sein.")
    if any(not isfinite(value) or value <= 0 for values in (highs, lows, closes) for value in values):
        raise ValueError("Barrierenpreise müssen positiv und endlich sein.")
    if not 1 <= max_bars <= min(len(highs), len(lows), len(closes)):
        raise ValueError("max_bars liegt außerhalb der verfügbaren Kerzen.")
    if target_bps <= 0 or stop_bps <= 0:
        raise ValueError("Target und Stop müssen positiv sein.")
    upper = entry * (1 + target_bps / 10_000)
    lower = entry * (1 - stop_bps / 10_000)
    for index in range(max_bars):
        if highs[index] >= upper:
            return "BUY", index + 1
        if lows[index] <= lower:
            return "SELL", index + 1
    return "HOLD", max_bars


def neighbor_test(center_score, neighbor_scores, *, max_degradation=0.25):
    """Centre parameter must stay positive and not collapse versus its neighbours."""
    scores = [float(score) for score in neighbor_scores]
    if not scores or not all(isfinite(score) for score in scores + [float(center_score)]):
        raise ValueError("Nachbartest benötigt endliche Scores.")
    center = float(center_score)
    best = max(scores)
    floor = best * (1 - max(0.0, min(float(max_degradation), 0.9)))
    passed = center > 0 and center >= floor
    return {"passed": passed, "center": center, "best_neighbor": best,
            "floor": round(floor, 6), "degradation": round(1 - center / best, 4) if best > 0 else None}
