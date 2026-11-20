"""Causal price-reaction labels for financial headlines.

A headline is scored at its first available second. The label is the mid-price
change over the following horizon, after a cost hurdle. Nothing future is read
when the headline is scheduled.
"""
from __future__ import annotations

from math import isfinite

from market import MAX_AGE_SECONDS

HORIZON_SECONDS = 30 * 60
SETTLEMENT_GRACE_SECONDS = 120
HURDLE_BPS = 20.0


def reaction_label(entry, exit_price, *, hurdle_bps=HURDLE_BPS):
    """Return positive/negative/neutral or None for unusable prices."""
    try:
        entry, exit_price = float(entry), float(exit_price)
    except (TypeError, ValueError):
        return None
    if not (isfinite(entry) and isfinite(exit_price) and entry > 0 and exit_price > 0):
        return None
    change = (exit_price / entry - 1) * 10_000
    if not isfinite(change):
        return None
    if change > hurdle_bps:
        return "positive", round(change, 2)
    if change < -hurdle_bps:
        return "negative", round(change, 2)
    return "neutral", round(change, 2)


def schedule(stories, scores, prices, *, now, horizon=HORIZON_SECONDS, price_times=None):
    """Create one pending reaction per market mentioned by a scored story."""
    rows = []
    for story, score in zip(stories, scores):
        if not story.published <= score.available <= now:
            continue
        for symbol in story.symbols:
            entry = prices.get(symbol)
            observed = now if price_times is None else price_times.get(symbol, 0)
            if not entry or not 0 <= now - observed <= MAX_AGE_SECONDS:
                continue
            rows.append({
                "digest": story.digest,
                "symbol": symbol,
                "text": story.text,
                "published_at": story.published,
                "available_at": score.available,
                "entry": float(entry),
                "due": max(score.available, observed) + horizon,
                "score": float(score.score),
            })
    return rows


def resolve(pending, prices, *, now, hurdle_bps=HURDLE_BPS, price_times=None):
    """Resolve mature observations; keep the rest. Returns (open, labels)."""
    still_open, labels = [], []
    for row in pending:
        due = row["due"]
        if due > now:
            still_open.append(row)
            continue
        deadline = due + SETTLEMENT_GRACE_SECONDS
        symbol = row["symbol"]
        observed = now if price_times is None else price_times.get(symbol, 0)
        result = reaction_label(row["entry"], prices.get(symbol), hurdle_bps=hurdle_bps) \
            if due <= observed <= min(now, deadline) else None
        if result is None:
            if now < deadline:
                still_open.append(row)
            continue
        label, change = result
        labels.append({
            "digest": row["digest"],
            "text": row["text"],
            "label": label,
            "label_source": "price_reaction",
            "symbol": row["symbol"],
            "published_at": _iso(row["published_at"]),
            "available_at": _iso(row["available_at"]),
            "labeled_at": _iso(now),
            "return_bps": change,
        })
    return still_open, labels


def _iso(timestamp):
    from datetime import UTC, datetime
    return datetime.fromtimestamp(float(timestamp), UTC).isoformat()
