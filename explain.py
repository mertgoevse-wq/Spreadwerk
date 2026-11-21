"""Plain-language reason for the current paper decision.

The dashboard can show a number, but not why a family stays out.  This module
turns the same causal inputs the backtest uses into one short explanation:
warm-up, no signal, confirmed downtrend, costs above the target, or an allowed
entry.  It never creates an order.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from model_features import BUY, HOLD, SELL  # noqa: E402
from regime import classify_regime, gate_signal  # noqa: E402
from strategies import SIGNALS  # noqa: E402
from walk_forward import Costs, TARGET_BPS  # noqa: E402

ACTION_NAMES = {BUY: "BUY", SELL: "SELL", HOLD: "HOLD"}
MIN_BARS = 200


def decision(action, regime, costs, *, gate_probability=None, threshold=0.55):
    """Return a stable explanation for one already-computed action."""
    round_trip_bps = round(2 * (costs.fee_bps + costs.slippage_bps), 2)
    blocked = []
    if action != BUY:
        blocked.append("kein_einstiegssignal")
    _gated, reason = gate_signal(ACTION_NAMES.get(action, "HOLD"), regime)
    if reason:
        blocked.append(reason)
    if round_trip_bps >= TARGET_BPS:
        blocked.append("kosten_ueber_ziel")
    if gate_probability is not None and gate_probability < threshold:
        blocked.append("meta_gate")
    if blocked:
        action_name = "HOLD"
    else:
        action_name = "BUY"
    reasons = {}
    if "kein_einstiegssignal" in blocked:
        reasons["kein_einstiegssignal"] = (
            f"Kein Einstiegssignal am letzten Bar (Familie: {ACTION_NAMES.get(action, '?')}).")
    if "regime_down" in blocked:
        reasons["regime_down"] = "Bestätigter Abwärtstrend; neue Long-Einstiege sind gesperrt."
    if "kosten_ueber_ziel" in blocked:
        reasons["kosten_ueber_ziel"] = (
            f"Rundlauf {round_trip_bps:.1f} bp kostet mehr als das {TARGET_BPS:.0f}-bp-Ziel.")
    if "meta_gate" in blocked:
        reasons["meta_gate"] = (
            f"Meta-Gate {gate_probability:.2f} liegt unter der Schwelle {threshold:.2f}.")
    return {
        "action": action_name, "raw_action": ACTION_NAMES.get(action, "?"),
        "blocked_by": blocked,
        "reasons": [reasons[key] for key in blocked],
        "regime": regime,
        "round_trip_bps": round_trip_bps,
        "net_target_bps": round(TARGET_BPS - round_trip_bps, 2),
        "gate_probability": gate_probability,
        "mode": "PAPER_ONLY", "orders": 0,
    }


def explain(bars, family, *, costs=None, index=None, gate_probability=None):
    if family not in SIGNALS:
        raise ValueError("Unbekannte Strategiefamilie.")
    if len(bars) < MIN_BARS:
        return {"action": "HOLD", "raw_action": "HOLD", "blocked_by": ["warmup"],
                "reasons": [f"Nur {len(bars)} Bars; mindestens {MIN_BARS} nötig."],
                "regime": {"trend": "unknown", "volatility": "unknown"},
                "mode": "PAPER_ONLY", "orders": 0}
    index = len(bars) - 1 if index is None else index
    signals = SIGNALS[family](bars)
    action = signals.get(index, HOLD)
    regime = classify_regime([bar.close for bar in bars[:index + 1]])
    return decision(action, regime, costs or Costs(10, 5),
                    gate_probability=gate_probability)


def main():
    parser = argparse.ArgumentParser(description="Warum kein Trade? Erklärung für einen Markt")
    parser.add_argument("--symbol", default="SAP.DE")
    parser.add_argument("--family", default="supertrend")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    from global_markets import WorldMarkets
    world = WorldMarkets(args.data_dir)
    bars = world.series(args.symbol)
    print(json.dumps({"symbol": args.symbol, "family": args.family,
                      **explain(bars, args.family)}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
