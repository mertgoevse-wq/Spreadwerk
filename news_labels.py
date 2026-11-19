"""Causal price-reaction labels for financial headlines.

A headline is scored at its first available second. The label is the mid-price
change over the following horizon, after a cost hurdle. Nothing future is read
when the headline is scheduled.
"""
from __future__ import annotations

from math import isfinite

HORIZON_SECONDS = 30 * 60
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
    if change > hurdle_bps:
        return "positive", round(change, 2)
    if change < -hurdle_bps:
        return "negative", round(change, 2)
    return "neutral", round(change, 2)


def schedule(stories, scores, prices, *, now, horizon=HORIZON_SECONDS):
    """Create one pending reaction per market mentioned by a scored story."""
    rows = []
    for story, score in zip(stories, scores):
        for symbol in story.symbols:
            entry = prices.get(symbol)
            if not entry:
                continue
            rows.append({
                "digest": story.digest,
                "symbol": symbol,
                "text": story.text,
                "published_at": story.published,
                "available_at": score.available,
                "entry": float(entry),
                "due": float(score.available) + horizon,
                "score": float(score.score),
            })
    return rows


def resolve(pending, prices, *, now, hurdle_bps=HURDLE_BPS):
    """Resolve mature observations; keep the rest. Returns (open, labels)."""
    still_open, labels = [], []
    for row in pending:
        if row["due"] > now:
            still_open.append(row)
            continue
        exit_price = prices.get(row["symbol"])
        result = reaction_label(row["entry"], exit_price, hurdle_bps=hurdle_bps)
        if result is None:
            continue
        label, change = result
        labels.append({
            "text": row["text"],
            "label": label,
            "label_source": "price_reaction",
            "symbol": row["symbol"],
            "published_at": _iso(row["published_at"]),
            "available_at": _iso(row["available_at"]),
            "return_bps": change,
        })
    return still_open, labels


def _iso(timestamp):
    from datetime import UTC, datetime
    return datetime.fromtimestamp(float(timestamp), UTC).isoformat()
