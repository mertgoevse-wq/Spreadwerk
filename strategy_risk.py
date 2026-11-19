"""Paper-only kill lines and strategy correlation gates.

Limits are deliberately conservative: a strategy is killed at 2x its tested
drawdown (at least +3 percentage points), after a losing live sample of 30
trades, or when its return correlation to an accepted strategy exceeds 0.6.
"""
from __future__ import annotations

from math import isfinite, sqrt

MAX_CORRELATION = 0.6
MIN_LIVE_TRADES = 30


def _finite(value):
    return isinstance(value, (int, float)) and isfinite(float(value))


def kill_line(tested_drawdown_pct, tested_trades=0):
    tested = max(0.0, float(tested_drawdown_pct or 0.0))
    return round(max(5.0, tested * 2.0, tested + 3.0), 2)


def assess(*, tested_drawdown_pct, live_drawdown_pct, live_trades, live_pnl_eur,
           correlation=0.0, max_correlation=MAX_CORRELATION):
    if not all(_finite(value) for value in
               (tested_drawdown_pct, live_drawdown_pct, live_trades, live_pnl_eur, correlation)):
        raise ValueError("Risikowerte müssen endliche Zahlen sein.")
    line = kill_line(tested_drawdown_pct)
    reasons = []
    if live_drawdown_pct >= line:
        reasons.append(f"Live-Drawdown {live_drawdown_pct:.2f}% >= Kill-Linie {line:.2f}%.")
    if abs(correlation) > max_correlation:
        reasons.append(f"Korrelation {correlation:.2f} > {max_correlation:.2f}.")
    if live_trades >= MIN_LIVE_TRADES and live_pnl_eur <= 0:
        reasons.append(f"{live_trades} Live-Trades ohne positiven PnL.")
    status = "KILL" if reasons else ("WATCH" if live_trades < MIN_LIVE_TRADES else "KEEP")
    return {"status": status, "kill_line_pct": line, "correlation_limit": max_correlation,
            "live_trades": int(live_trades), "reasons": reasons, "paper_only": True}


def correlation(first, second):
    if len(first) != len(second) or len(first) < 3:
        raise ValueError("Für Korrelation werden zwei gleich lange Reihen mit >= 3 Werten benötigt.")
    a = [float(value) for value in first]
    b = [float(value) for value in second]
    if not all(_finite(value) for value in a + b):
        raise ValueError("Korrelationsreihen müssen endlich sein.")
    mean_a, mean_b = sum(a) / len(a), sum(b) / len(b)
    numerator = sum((x - mean_a) * (y - mean_b) for x, y in zip(a, b))
    denominator = sqrt(sum((x - mean_a) ** 2 for x in a) * sum((y - mean_b) ** 2 for y in b))
    return 0.0 if denominator == 0 else numerator / denominator


def correlation_gate(returns_by_strategy, limit=MAX_CORRELATION):
    """Return accepted strategies and every rejected pair above the limit."""
    accepted, rejected = [], []
    names = list(returns_by_strategy)
    for index, name in enumerate(names):
        conflicts = []
        for other in accepted:
            value = correlation(returns_by_strategy[name], returns_by_strategy[other])
            if abs(value) > limit:
                conflicts.append({"other": other, "correlation": round(value, 4)})
        if conflicts:
            rejected.append({"strategy": name, "conflicts": conflicts})
        else:
            accepted.append(name)
    return {"accepted": accepted, "rejected": rejected, "limit": limit}
