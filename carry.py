"""Term-structure and carry research, with an honest data boundary.

Carry is the return from rolling a futures position along the curve.  For a
long position the annualised roll yield is ``(front / back) ** (12 / months) - 1``:
positive when the curve is in backwardation, negative in contango.

Two modes exist:

* **Commodity curves** from a supplied point-in-time curve store
  (``<data-dir>/global/curves.json``).  No free, licence-clean commodity curve
  feed is wired in this project, so without that file the report says
  ``insufficient_data`` rather than inventing a curve.
* **VIX term structure** from the public Yahoo indices ``^VIX``, ``^VIX3M`` and
  ``^VIX6M``.  This is a real, free curve and is measured here.  It is a
  volatility-risk-premium proxy, not a commodity futures position.

Both modes share the same rule: the signal uses only closes strictly before the
rebalance, exposure changes pay a cost, and the last 40 % of the sample is read
only once as a holdout.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from model_features import Bar

CURVE_FILE = "curves.json"
CONTANGO_THRESHOLD = 0.0
MIN_CURVE_POINTS = 2
HOLDOUT_SHARE = 0.40


def annualized_roll(front: float, back: float, months: float) -> float:
    """Annualised roll yield of a long position, in decimal form."""
    if not all(isinstance(value, (int, float)) and not isinstance(value, bool)
               for value in (front, back, months)):
        raise ValueError("Kurve benötigt Zahlen.")
    if front <= 0 or back <= 0 or months <= 0:
        raise ValueError("Kurve benötigt positive Preise und Laufzeiten.")
    return (float(front) / float(back)) ** (12.0 / float(months)) - 1.0


def curve_roll(points) -> float:
    """Roll yield of a curve ``[(months, price), ...]`` at the front two points."""
    cleaned = sorted((float(month), float(price)) for month, price in points
                     if float(month) > 0 and float(price) > 0)
    if len(cleaned) < MIN_CURVE_POINTS:
        raise ValueError("Mindestens zwei Kurvenpunkte erforderlich.")
    (front_month, front), (back_month, back) = cleaned[0], cleaned[1]
    return annualized_roll(front, back, back_month - front_month)


def carry_state(roll: float, *, threshold=CONTANGO_THRESHOLD) -> str:
    """Classify a roll yield without hiding the numeric value."""
    if roll > threshold:
        return "backwardation"
    if roll < -threshold:
        return "contango"
    return "flat"


def curve_signal(curves: dict, day: str, *, threshold=CONTANGO_THRESHOLD):
    """Carry state per symbol on ``day``; only that day's curve is used."""
    snapshot = curves.get(day)
    if not isinstance(snapshot, dict):
        return None
    out = {}
    for symbol, points in snapshot.items():
        try:
            roll = curve_roll(points)
        except (TypeError, ValueError):
            continue
        out[symbol] = {"roll": round(roll, 6), "state": carry_state(roll, threshold=threshold)}
    return out or None


def load_curves(path) -> dict:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    curves = payload.get("curves") if isinstance(payload, dict) else None
    return curves if isinstance(curves, dict) else {}


def _returns(bars):
    return [bars[index].close / bars[index - 1].close - 1
            for index in range(1, len(bars)) if bars[index - 1].close > 0]


def _close_map(bars):
    return {datetime.fromtimestamp(bar.start, UTC).date().isoformat(): bar.close
            for bar in bars}


def _aligned(*series):
    maps = [_close_map(bars) for bars in series]
    days = sorted(set.intersection(*(set(item) for item in maps))) if maps else []
    return days, maps


def _metrics(returns):
    if not returns:
        return None
    equity, peak, drawdown = 1.0, 1.0, 0.0
    for value in returns:
        equity *= 1 + value
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    years = len(returns) / 252
    cagr = (equity ** (1 / years) - 1) * 100 if years > 0 and equity > 0 else None
    return {"days": len(returns), "total_pct": round((equity - 1) * 100, 4),
            "cagr_pct": round(cagr, 4) if cagr is not None else None,
            "max_drawdown_pct": round(drawdown * 100, 4)}


def strategy_series(target_bars, states, *, costs_bps=10.0, rebalance=5,
                    holdout_share=HOLDOUT_SHARE):
    """Daily long/cash returns; the signal is the *previous* day's state.

    A state computed at the close of day ``D`` can only earn the return after
    that close, so the exposure for day ``D+1`` uses ``states[D]``.  Using the
    same day's state would be a same-bar lookahead.
    """
    if rebalance < 1:
        raise ValueError("Rebalance muss mindestens einen Tag betragen.")
    days = sorted(states)
    if len(days) < 250:
        return None
    prices = _close_map(target_bars)
    usable = [day for day in days if day in prices]
    if len(usable) < 250:
        return None
    strategy, passive, exposures = [], [], []
    exposure = 1.0
    previous_day = usable[0]
    for index in range(1, len(usable)):
        day = usable[index]
        if prices[previous_day] <= 0:
            previous_day = day
            continue
        market = prices[day] / prices[previous_day] - 1
        cost = 0.0
        if index % rebalance == 0:
            state = states[previous_day].get("state", "flat")
            target = 1.0 if state == "backwardation" else 0.0
            cost = abs(target - exposure) * costs_bps / 10_000
            exposure = target
        exposures.append(exposure)
        strategy.append(exposure * market - cost)
        passive.append(market)
        previous_day = day
    return strategy, passive, exposures


def evaluate_signal(target_bars, states, *, costs_bps=10.0, rebalance=5,
                    holdout_share=HOLDOUT_SHARE):
    """Apply a long/cash signal to one price series."""
    series = strategy_series(target_bars, states, costs_bps=costs_bps,
                             rebalance=rebalance)
    if series is None:
        return None
    strategy, passive, exposures = series
    if len(strategy) < 250:
        return None
    cut = int(len(strategy) * (1 - holdout_share))
    return {
        "rule": ("long when the curve is in backwardation, cash otherwise; "
                 "signal from the previous close, cost on exposure changes"),
        "costs_bps": costs_bps, "rebalance_days": rebalance,
        "samples": len(strategy),
        "full": {"strategy": _metrics(strategy), "passive": _metrics(passive)},
        "selection": {"strategy": _metrics(strategy[:cut]), "passive": _metrics(passive[:cut])},
        "holdout": {"strategy": _metrics(strategy[cut:]), "passive": _metrics(passive[cut:])},
        "average_exposure": round(sum(exposures) / len(exposures), 4),
    }


def vix_term_structure(world, data_dir, *, symbols=("^VIX", "^VIX3M", "^VIX6M")):
    """Load the public VIX curve without touching the world-market catalog."""
    from global_markets import fetch_chart

    directory = Path(data_dir) / "global" / "term-structure"
    directory.mkdir(parents=True, exist_ok=True)
    out, errors = {}, {}
    for symbol in symbols:
        path = directory / f"{symbol.replace('^', '')}.json"
        bars = []
        if path.exists():
            try:
                rows = json.loads(path.read_text(encoding="utf-8"))
                bars = [Bar(int(row[0]), int(row[0]) + 86_400, *(float(value) for value in row[1:6]))
                        for row in rows if len(row) >= 6]
            except (OSError, ValueError, TypeError):
                bars = []
        if len(bars) < 250:
            try:
                bars = fetch_chart(symbol)
            except (OSError, ValueError) as exc:
                errors[symbol] = str(exc)[:120]
                continue
            path.write_text(json.dumps([[bar.start, bar.open, bar.high, bar.low,
                                         bar.close, bar.volume] for bar in bars],
                                       separators=(",", ":")), encoding="utf-8")
        out[symbol] = bars
    return out, errors


def vix_states(vix_bars, vix3m_bars, *, threshold=0.0):
    """Curve state from the previous day's VIX and three-month VIX closes."""
    short, long = _close_map(vix_bars), _close_map(vix3m_bars)
    days = sorted(set(short) & set(long))
    states = {}
    for day in days:
        if short[day] <= 0 or long[day] <= 0:
            continue
        # A long volatility-futures position rolls from VIX to VIX3M.  The
        # annualised slope is negative in contango, so risk-on is "backwardation"
        # of the volatility curve (short-dated above three-month).
        roll = (short[day] / long[day]) ** 12 - 1
        states[day] = {"roll": round(roll, 6), "state": carry_state(roll, threshold=threshold),
                       "ratio_3m": round(long[day] / short[day], 6)}
    return states


def commodity_report(data_dir):
    """Report the commodity-curve mode without inventing a missing curve."""
    curves = load_curves(Path(data_dir) / "global" / CURVE_FILE)
    if not curves:
        return {"status": "insufficient_data",
                "reason": ("Keine Punkt-in-Zeit-Terminkurven unter data/global/curves.json. "
                           "Der Curvedatensatz ist lizenzpflichtig; ohne ihn wird keine "
                           "Carry-Zahl erfunden."),
                "curves": 0, "symbols": [], "orders": 0}
    symbols = sorted({symbol for snapshot in curves.values() if isinstance(snapshot, dict)
                      for symbol in snapshot})
    return {"status": "ready", "curves": len(curves), "symbols": symbols,
            "first": min(curves), "last": max(curves), "orders": 0,
            "note": "Nur Curve-States; die Handelsrendite braucht zusätzlich Spot- und Rollpfad."}


def report(data_dir, world=None, *, costs_bps=10.0, rebalance=5):
    """Full term-structure report: measured VIX mode plus commodity boundary."""
    data_dir = Path(data_dir)
    series, errors = vix_term_structure(world, data_dir) if world is not None else ({}, {})
    payload = {"mode": "PAPER_ONLY",
               "commodity": commodity_report(data_dir),
               "vix": {"status": "insufficient_data", "errors": errors},
               "orders": 0,
               "note": ("VIX-Kurve ist ein Volatilitätsproxy, kein Rohstoff-Future. "
                        "Der Signalwert stammt ausschließlich aus dem Vortag.")}
    if {"^VIX", "^VIX3M"} <= set(series):
        states = vix_states(series["^VIX"], series["^VIX3M"])
        spx = series.get("^GSPC")
        if spx is None and world is not None:
            spx = world.series("^GSPC")
        if spx:
            measurement = evaluate_signal(spx, states, costs_bps=costs_bps, rebalance=rebalance)
            if measurement:
                payload["vix"] = {"status": "measured", **measurement,
                                  "states": {"backwardation": sum(
                                      1 for row in states.values() if row["state"] == "backwardation"),
                                      "contango": sum(1 for row in states.values()
                                                      if row["state"] == "contango")}}
    return payload
