"""Causal strategy candidates sharing one paper-accounting interface.

Every signal at bar ``i`` may only use bars ``<= i`` and is executed at the
next bar open.  The module deliberately keeps the existing cross-exchange
paper/arbitrage engine untouched; it adds comparable bar strategies and marks
families that need additional quote data as unavailable instead of faking
their results.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite
from statistics import fmean, pstdev

from model_features import BUY, HOLD, SELL
from model_portfolio import Risk, replay


@dataclass(frozen=True)
class Spec:
    key: str
    family: str
    description: str
    available: bool = True
    reason: str = ""


def _mean(values):
    return fmean(values) if values else None


def _zscore(values):
    if len(values) < 2:
        return 0.0
    deviation = pstdev(values)
    return 0.0 if deviation == 0 else (values[-1] - fmean(values)) / deviation


def momentum_signals(bars):
    """20/50 close trend; long-only BUY/SELL, no same-bar execution."""
    out = {}
    for index in range(50, len(bars) - 1):
        short = _mean([bar.close for bar in bars[index - 19:index + 1]])
        long = _mean([bar.close for bar in bars[index - 49:index + 1]])
        if short is None or long is None:
            continue
        action = BUY if short > long else SELL
        out[index + 1] = action
    return out


def mean_reversion_signals(bars):
    """Buy a negative 20-bar z-score, exit at the mean."""
    out = {}
    holding = False
    for index in range(20, len(bars) - 1):
        closes = [bar.close for bar in bars[index - 19:index + 1]]
        z = _zscore(closes)
        if not holding and z <= -1.0:
            out[index + 1] = BUY
            holding = True
        elif holding and z >= 0.0:
            out[index + 1] = SELL
            holding = False
    return out


def breakout_signals(bars):
    """Donchian 20/10 breakout with a strict prior-window comparison."""
    out = {}
    holding = False
    for index in range(20, len(bars) - 1):
        prior = bars[index - 20:index]
        if not holding and bars[index].close > max(bar.high for bar in prior):
            out[index + 1] = BUY
            holding = True
        elif holding and bars[index].close < min(bar.low for bar in prior[-10:]):
            out[index + 1] = SELL
            holding = False
    return out


def imbalance_signals(bars):
    """Orderbook-imbalance proxy; missing book data produces no signal."""
    out = {}
    holding = False
    for index in range(20, len(bars) - 1):
        value = bars[index].imbalance
        if not isfinite(value):
            continue
        if not holding and value >= 0.20:
            out[index + 1] = BUY
            holding = True
        elif holding and value <= -0.20:
            out[index + 1] = SELL
            holding = False
    return out


def spread_regime_signals(bars):
    """Trade the trend only while the spread is at or below its 20-bar median."""
    out = {}
    holding = False
    for index in range(20, len(bars) - 1):
        spreads = [bar.spread_bps for bar in bars[index - 19:index + 1]
                   if isfinite(bar.spread_bps)]
        if len(spreads) < 10:
            continue
        ordered = sorted(spreads)
        median = ordered[len(ordered) // 2]
        cheap = bars[index].spread_bps <= median
        trend = bars[index].close > _mean([bar.close for bar in bars[index - 19:index + 1]])
        if not holding and cheap and trend:
            out[index + 1] = BUY
            holding = True
        elif holding and (not cheap or not trend):
            out[index + 1] = SELL
            holding = False
    return out


def pair_signals(first, second, *, window=30, entry=1.5):
    """Relative-value pair signals on two already aligned bar series."""
    if len(first) != len(second):
        raise ValueError("Paarreihen müssen gleich lang sein.")
    out = {}
    holding = False
    for index in range(window, len(first) - 1):
        ratios = [a.close / b.close for a, b in zip(first[index - window + 1:index + 1],
                                                    second[index - window + 1:index + 1])]
        z = _zscore(ratios)
        if not holding and z <= -entry:
            out[index + 1] = BUY
            holding = True
        elif holding and z >= 0.0:
            out[index + 1] = SELL
            holding = False
    return out


SPECS = {
    "momentum": Spec("momentum", "Momentum/Trend", "20/50-SMA-Trend, Ausführung am nächsten Open."),
    "mean_reversion": Spec("mean_reversion", "Mean Reversion", "20-Bar-Z-Score <= -1 kaufen, bei 0 schließen."),
    "breakout": Spec("breakout", "Donchian Breakout", "20-Bar-Hoch als Einstieg, 10-Bar-Tief als Ausstieg."),
    "imbalance": Spec("imbalance", "Orderbook Imbalance", "Buch-Imbalance-Schwelle ohne synthetische Buchdaten."),
    "spread_regime": Spec("spread_regime", "Spread/Volatilitäts-Regime", "Trend nur bei Spread <= 20-Bar-Median."),
    "pair_zscore": Spec("pair_zscore", "Statistical Arbitrage", "Relative Z-Score; benötigt zwei ausgerichtete Reihen.",
                         available=False, reason="Paar-Serie muss explizit übergeben werden."),
    "triangular": Spec("triangular", "Triangular Arbitrage", "Drei Quotes derselben Börse.",
                       available=False, reason="Dreiecksquote ist im aktuellen Kerzenpfad nicht enthalten."),
}

SIGNALS = {
    "momentum": momentum_signals,
    "mean_reversion": mean_reversion_signals,
    "breakout": breakout_signals,
    "imbalance": imbalance_signals,
    "spread_regime": spread_regime_signals,
}


def registry():
    return [asdict(item) for item in SPECS.values()]


def compare(bars, rules, *, risk=None, initial=25):
    """Run every available family on one series with identical costs.

    Negative ending equity is rejected; ending below buy-and-hold is not
    qualified.  Nothing here promotes a strategy or touches the live gate.
    """
    if len(bars) < 100:
        raise ValueError("Mindestens 100 Kerzen für den Strategievergleich erforderlich.")
    risk = risk or Risk(fee_bps=80, slippage_bps=5)
    first, last = 80, len(bars) - 1
    buy_hold = replay(bars, {first: BUY}, first, last, rules, risk, passive=True)
    results = []
    for key, spec in SPECS.items():
        if not spec.available:
            results.append({"key": key, "family": spec.family, "available": False,
                            "status": "NOT_TESTABLE", "reason": spec.reason})
            continue
        signals = SIGNALS[key](bars)
        summary = replay(bars, signals, first, last, rules, risk)
        over = round(summary["ending_eur"] - buy_hold["ending_eur"], 8)
        if summary["ending_eur"] < initial:
            status = "REJECTED_NEGATIVE"
        elif not summary["round_trips"]:
            status = "NO_TRADES"
        elif over <= 0:
            status = "NOT_QUALIFIED"
        else:
            status = "PAPER_CANDIDATE"
        results.append({"key": key, "family": spec.family, "available": True,
                        "status": status, "signals": len(signals),
                        "over_buy_hold_eur": over, **summary})
    results.sort(key=lambda item: item.get("ending_eur", 0), reverse=True)
    return {
        "synthetic": False,
        "note": "Historischer Kerzenvergleich; keine Live-Order und keine Gewinngarantie.",
        "costs": asdict(risk), "buy_hold": buy_hold, "initial_eur": initial,
        "results": results,
    }
