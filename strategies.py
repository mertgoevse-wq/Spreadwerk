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


def rsi_signals(bars, period=14):
    """Classic RSI mean reversion: buy oversold, exit after the mid-band."""
    out = {}
    holding = False
    for index in range(period, len(bars) - 1):
        changes = [bars[i].close - bars[i - 1].close for i in range(index - period + 1, index + 1)]
        gains = sum(max(change, 0.0) for change in changes) / period
        losses = sum(max(-change, 0.0) for change in changes) / period
        rsi = 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)
        if not holding and rsi <= 30:
            out[index + 1] = BUY
            holding = True
        elif holding and rsi >= 55:
            out[index + 1] = SELL
            holding = False
    return out


def bollinger_signals(bars, window=20):
    """Buy below the lower band, exit at the rolling mean."""
    out = {}
    holding = False
    for index in range(window - 1, len(bars) - 1):
        closes = [bar.close for bar in bars[index - window + 1:index + 1]]
        mean = _mean(closes)
        deviation = pstdev(closes)
        if not holding and closes[-1] < mean - 2 * deviation:
            out[index + 1] = BUY
            holding = True
        elif holding and closes[-1] >= mean:
            out[index + 1] = SELL
            holding = False
    return out


def rsi_trend_signals(bars):
    """Take RSI pullbacks only in a positive 20/50 trend."""
    trend = momentum_signals(bars)
    return {index: action for index, action in rsi_signals(bars).items()
            if action == SELL or trend.get(index) == BUY}


def _ema(values, period):
    out = [None] * len(values)
    if not values:
        return out
    alpha = 2 / (period + 1)
    out[0] = values[0]
    for index in range(1, len(values)):
        out[index] = alpha * values[index] + (1 - alpha) * out[index - 1]
    return out


def macd_signals(bars, fast=12, slow=26, signal=9):
    """MACD line crossing its signal line, executed on the next bar."""
    closes = [bar.close for bar in bars]
    fast_line, slow_line = _ema(closes, fast), _ema(closes, slow)
    macd = [a - b for a, b in zip(fast_line, slow_line)]
    signal_line = _ema(macd, signal)
    out = {}
    holding = False
    for index in range(slow, len(bars) - 1):
        if macd[index] is None or signal_line[index] is None:
            continue
        above = macd[index] > signal_line[index]
        if not holding and above and macd[index - 1] <= signal_line[index - 1]:
            out[index + 1] = BUY
            holding = True
        elif holding and not above and macd[index - 1] >= signal_line[index - 1]:
            out[index + 1] = SELL
            holding = False
    return out


def _atr(bars, period=14):
    """Wilder ATR per bar; the value at ``i`` only uses bars up to ``i``."""
    out = [None] * len(bars)
    ranges = []
    for index, bar in enumerate(bars):
        prior = bars[index - 1].close if index else bar.close
        ranges.append(max(bar.high - bar.low, abs(bar.high - prior), abs(bar.low - prior)))
        if index == period:
            out[index] = fmean(ranges[1:period + 1])
        elif index > period and out[index - 1] is not None:
            out[index] = (out[index - 1] * (period - 1) + ranges[index]) / period
    return out


def supertrend_signals(bars, period=14, multiplier=3.0):
    """ATR trailing channel (Supertrend): long while the trend is up.

    The band is tightened only with information from earlier closes, so a fold
    that starts later cannot borrow a future turning point.
    """
    out = {}
    atr = _atr(bars, period)
    upper = lower = None
    trend = 0
    holding = False
    for index in range(period + 1, len(bars) - 1):
        value = atr[index]
        if value is None:
            continue
        middle = (bars[index].high + bars[index].low) / 2
        basic_upper, basic_lower = middle + multiplier * value, middle - multiplier * value
        if upper is None:
            upper, lower = basic_upper, basic_lower
        else:
            upper = min(basic_upper, upper) if bars[index - 1].close <= upper else basic_upper
            lower = max(basic_lower, lower) if bars[index - 1].close >= lower else basic_lower
        close = bars[index].close
        previous = trend
        if close > upper:
            trend = 1
        elif close < lower:
            trend = -1
        if trend == previous:
            continue
        if trend == 1 and not holding:
            out[index + 1] = BUY
            holding = True
        elif trend == -1 and holding:
            out[index + 1] = SELL
            holding = False
    return out


def dual_momentum_signals(bars, fast=50, slow=200, lookback=90):
    """Absolute plus relative momentum with a slow regime filter."""
    out = {}
    holding = False
    for index in range(slow, len(bars) - 1):
        closes = [bar.close for bar in bars[index - slow + 1:index + 1]]
        fast_mean = fmean(closes[-fast:])
        slow_mean = fmean(closes)
        momentum = bars[index].close / bars[index - lookback].close - 1
        if not holding and fast_mean > slow_mean and momentum > 0:
            out[index + 1] = BUY
            holding = True
        elif holding and (fast_mean < slow_mean or momentum < 0):
            out[index + 1] = SELL
            holding = False
    return out


def squeeze_breakout_signals(bars, window=20, lookback=120):
    """Volatility squeeze: buy an upper-band break after a quiet regime."""
    out = {}
    holding = False
    deviations = [0.0] * len(bars)
    bandwidths = [None] * len(bars)
    for index in range(window - 1, len(bars)):
        closes = [bar.close for bar in bars[index - window + 1:index + 1]]
        mean = fmean(closes)
        deviation = pstdev(closes)
        deviations[index] = deviation
        bandwidths[index] = 2 * deviation / mean if mean > 0 else None
    for index in range(window + 60, len(bars) - 1):
        current = bandwidths[index]
        prior = [value for value in bandwidths[index - lookback:index] if value is not None]
        if current is None or len(prior) < 60:
            continue
        ordered = sorted(prior)
        threshold = ordered[int(len(ordered) * 0.30)]
        close = bars[index].close
        mean = fmean([bar.close for bar in bars[index - window + 1:index + 1]])
        if not holding and current <= threshold and close > mean + 2 * deviations[index]:
            out[index + 1] = BUY
            holding = True
        elif holding and close < mean:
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
    "rsi_reversion": Spec("rsi_reversion", "RSI Mean Reversion", "RSI 14 <= 30 kaufen, ab 55 schließen."),
    "rsi_trend": Spec("rsi_trend", "RSI + Trend", "RSI-Einstieg nur oberhalb des 20/50-Trendfilters."),
    "bollinger": Spec("bollinger", "Bollinger Bands", "Unteres 20-Bar-Band kaufen, am Mittelwert schließen."),
    "macd": Spec("macd", "MACD", "MACD 12/26 kreuzt Signal 9; Ausführung am nächsten Open."),
    "supertrend": Spec("supertrend", "ATR Supertrend", "ATR-Kanal 14/3 als Trendfolge, Ausstieg beim Drehen."),
    "dual_momentum": Spec("dual_momentum", "Duales Momentum", "50/200-Trendfilter plus 90-Tage-Momentum."),
    "squeeze_breakout": Spec("squeeze_breakout", "Volatilitäts-Squeeze", "Ausbruch aus dem unteren Bollinger-Bandbreiten-Quantil."),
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
    "rsi_reversion": rsi_signals,
    "rsi_trend": rsi_trend_signals,
    "bollinger": bollinger_signals,
    "macd": macd_signals,
    "supertrend": supertrend_signals,
    "dual_momentum": dual_momentum_signals,
    "squeeze_breakout": squeeze_breakout_signals,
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
