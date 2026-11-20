"""CUSUM event filter and dollar bars.

Both transforms are causal: a bar or event at index ``i`` only uses trades up to
and including ``i``. They change the sampling grid, not the strategy rules.
"""
from __future__ import annotations

import math


def _finite(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{name} muss eine endliche Zahl sein.")
    return float(value)


def cusum_filter(prices, threshold_bps=100.0):
    """Return indices where the signed cumulative move exceeds the threshold.

    Implements the symmetric CUSUM of López de Prado: positive and negative
    deviations accumulate separately and reset to zero on an event.
    """
    if not isinstance(prices, (list, tuple)) or len(prices) < 2:
        raise ValueError("CUSUM benötigt mindestens zwei Preise.")
    threshold = _finite(threshold_bps, "Schwelle") / 10_000
    if threshold <= 0:
        raise ValueError("Schwelle muss positiv sein.")
    values = [_finite(price, "Preis") for price in prices]
    if any(price <= 0 for price in values):
        raise ValueError("Preise müssen positiv sein.")
    up = down = 0.0
    events = []
    for index in range(1, len(values)):
        change = values[index] / values[index - 1] - 1
        up = max(0.0, up + change)
        down = min(0.0, down + change)
        if up >= threshold:
            events.append(index)
            up = down = 0.0
        elif down <= -threshold:
            events.append(index)
            up = down = 0.0
    return events


def dollar_bars(trades, threshold_quote=1000.0):
    """Aggregate ``(timestamp, price, size)`` trades into constant-notional bars."""
    threshold = _finite(threshold_quote, "Notional-Schwelle")
    if threshold <= 0:
        raise ValueError("Notional-Schwelle muss positiv sein.")
    bars, current = [], None
    for trade in trades or ():
        if not isinstance(trade, (list, tuple)) or len(trade) < 3:
            raise ValueError("Trade muss (Zeit, Preis, Menge) enthalten.")
        timestamp = _finite(trade[0], "Zeit")
        price = _finite(trade[1], "Preis")
        size = _finite(trade[2], "Menge")
        if price <= 0 or size <= 0:
            raise ValueError("Preis und Menge müssen positiv sein.")
        if current is None:
            current = {"start": timestamp, "end": timestamp, "open": price, "high": price,
                       "low": price, "close": price, "volume": 0.0, "notional": 0.0, "trades": 0}
        current["end"] = timestamp
        current["high"] = max(current["high"], price)
        current["low"] = min(current["low"], price)
        current["close"] = price
        current["volume"] += size
        current["notional"] += price * size
        current["trades"] += 1
        if current["notional"] >= threshold:
            bars.append(current)
            current = None
    if current is not None:
        current["partial"] = True
        bars.append(current)
    return bars
