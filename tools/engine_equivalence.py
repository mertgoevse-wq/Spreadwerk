"""Compare the walk-forward simulation with the shared portfolio replay engine.

  python tools/engine_equivalence.py
  python tools/engine_equivalence.py --markets 5

Both sides pay the same fee and slippage. A non-zero exit status means the two
paths disagree, which would be a second, drifting backtest engine.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import walk_forward  # noqa: E402
from model_portfolio import Risk, replay  # noqa: E402
from strategies import SIGNALS  # noqa: E402

RULES = {"step": 1e-8, "min_base": 0.0, "min_quote": 0.0}


def synthetic(closes):
    return [SimpleNamespace(open=value * 0.999, high=value * 1.004, low=value * 0.996,
                            close=value, start=index, end=index + 1)
            for index, value in enumerate(closes)]


def compare(bars, family, first, last, costs):
    signals = SIGNALS[family](bars)
    direct = walk_forward.simulate(bars, signals, first, last, costs)
    shared = replay(
        bars, signals, first, last, RULES,
        Risk(fee_bps=costs.fee_bps, slippage_bps=costs.slippage_bps,
             max_position=1.0, close_stop=1.0, drawdown_limit=1.0),
    )
    diff = abs(direct["ending_eur"] - shared["ending_eur"])
    return {
        "family": family, "window": [first, last],
        "walk_forward_eur": direct["ending_eur"], "replay_eur": shared["ending_eur"],
        "difference_eur": round(diff, 8),
        "round_trips": [direct["round_trips"], shared["round_trips"]],
        "equal": diff < 1e-6 and direct["round_trips"] == shared["round_trips"],
    }


def series(length=320, step=0.0025):
    from math import exp, sin
    return [100 * exp(step * index + 0.02 * sin(index / 3)) for index in range(length)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--markets", type=int, default=1, help="Anzahl synthetischer Reihen")
    args = parser.parse_args()
    rows = []
    for market in range(max(1, args.markets)):
        bars = synthetic(series(step=0.0025 + 0.0004 * market))
        for family in ("momentum", "mean_reversion", "breakout", "rsi_reversion", "bollinger", "macd"):
            for costs in (walk_forward.Costs(0, 0), walk_forward.Costs(10, 5),
                          walk_forward.Costs(20, 10)):
                rows.append(compare(bars, family, 80, len(bars) - 1, costs))
    failed = [row for row in rows if not row["equal"]]
    worst = max((row["difference_eur"] for row in rows), default=0.0)
    print(json.dumps({"comparisons": len(rows), "mismatches": len(failed),
                      "worst_difference_eur": worst, "examples": failed[:5],
                      "sample": rows[:3], "paper_only": True}, ensure_ascii=False, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
