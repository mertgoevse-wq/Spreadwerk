"""Measure passive fills, then price the carry with the measured legs."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from funding_carry import SYMBOLS, review as carry_review  # noqa: E402
from maker_execution import review as maker_review  # noqa: E402


def _carry(data_dir, costs):
    if not costs:
        return None
    payload = carry_review(
        data_dir, spot_costs_bps=costs["spot_costs_bps"],
        perp_costs_bps=costs["perp_costs_bps"], allow_fetch=False,
    )
    return {
        "status": payload["status"],
        "candidate_count": payload["candidate_count"],
        "candidates": payload["candidates"],
        "costs": payload["parameters"],
        "results": [{
            "symbol": row["symbol"],
            "trades": (row.get("full") or {}).get("trades"),
            "mean_net_pct": (row.get("full") or {}).get("mean_net_pct"),
            "holdout_net_pct": (row.get("holdout") or {}).get("mean_net_pct"),
            "cost_headroom_bps_per_leg_side": row.get("cost_headroom_bps_per_leg_side"),
            "candidate": row.get("candidate"),
        } for row in payload["results"]],
    }


DEFAULT_MODES = (
    ("public", 10.0, 2.0, "Binance Regular ohne BNB: 10 bp Spot-Maker, 2 bp Perp-Maker"),
    ("realistic", 7.5, 1.8, "Binance Regular mit BNB-Rabatt: 7,5 bp Spot-Maker, 1,8 bp Perp-Maker"),
    ("reduced", 2.0, 2.0, "Annahme: 2 bp Spot-Maker, 2 bp Perp-Maker (kein gemessener Tarif)"),
)


def review(data_dir, *, modes=None):
    """Run public, realistic and assumed maker-fee scenarios on one sample."""
    modes = modes or DEFAULT_MODES
    scenarios = {}
    assumed = []
    for name, spot_fee, perp_fee, fee_note in modes:
        measured = maker_review(
            data_dir, SYMBOLS, maker_fee_spot_bps=spot_fee,
            maker_fee_perp_bps=perp_fee, max_leg_bps=5.0,
        )
        carry = _carry(data_dir, measured.get("carry_costs"))
        kind = "public" if name == "public" else "realistic" if name == "realistic" else "assumed"
        scenarios[name] = {"maker": measured, "carry": carry,
                           "fee_scenario": kind, "fee_note": fee_note}
        if kind == "assumed" and carry:
            assumed.extend({**row, "scenario": name}
                           for row in carry["results"] if row.get("candidate"))
    reduced_candidates = {
        row["symbol"] for row in ((scenarios.get("reduced") or {}).get(
            "carry") or {}).get("results", []) if row.get("candidate")
    }
    realistic_candidates = {
        row["symbol"] for row in ((scenarios.get("realistic") or {}).get(
            "carry") or {}).get("results", []) if row.get("candidate")
    }
    return {
        "status": ("measured" if any(value["maker"]["measured"]
                                     for value in scenarios.values())
                   else "insufficient_data"),
        "mode": "PAPER_ONLY",
        "source": "lokale Top-of-Book-Snapshots + Funding-Cache",
        "scenarios": scenarios,
        "candidate_count": 0,
        "assumed_candidate_count": len(assumed),
        "assumed_candidates": assumed,
        "realistic_candidate_count": len(realistic_candidates),
        "realistic_candidates": sorted(realistic_candidates),
        "reduced_survives_realistic": bool(
            reduced_candidates and reduced_candidates <= realistic_candidates
        ),
        "public_within_5bp": (scenarios.get("public") or {}).get(
            "maker", {}).get("legs_within_5bp"),
        "realistic_within_5bp": (scenarios.get("realistic") or {}).get(
            "maker", {}).get("legs_within_5bp"),
        "reduced_within_5bp": (scenarios.get("reduced") or {}).get(
            "maker", {}).get("legs_within_5bp"),
        "promotion_allowed": False,
        "orders": 0,
        "fee_sources": [
            "https://www.binance.com/en/fee/trading",
            "https://www.binance.com/en/vip-portal/liquidity-hub",
        ],
        "note": ("Der reduzierte Satz ist eine Annahme, kein gemessener Fill. "
                 "Der realistische Satz ist Binance Regular mit BNB-Rabatt "
                 "(7,5 bp Spot, 1,8 bp Perp) und schließt den Adverse-Abschlag "
                 "des Maker-Modells ein. Ein 0-bp-Spot-Maker-Programm setzt "
                 "eine gesonderte Zulassung voraus und wird nicht unterstellt. "
                 "Kein Ergebnis öffnet eine Order."),
    }


def main():
    parser = argparse.ArgumentParser(description="Maker-Fill-Test für Funding-Carry")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    payload = review(args.data_dir)
    out = args.data_dir / "backtests" / "maker-fill.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    pending.replace(out)
    print(f"{payload['status']} · Public 5 bp {payload['public_within_5bp']} · "
          f"Realistisch 5 bp {payload['realistic_within_5bp']} · "
          f"Reduziert 5 bp {payload['reduced_within_5bp']}")
    for name, scenario in payload["scenarios"].items():
        maker = scenario["maker"]
        carry = scenario["carry"] or {}
        suffix = " (Gebührenannahme)" if scenario["fee_scenario"] == "assumed" else ""
        print(f"  {name:<8} Snapshots {maker['measured']} · "
              f"innerhalb {maker['within_budget']} · "
              f"Carry-Kandidaten {carry.get('candidate_count')}{suffix}")
    print(f"Promotion-Kandidaten: {payload['candidate_count']} · "
          f"nur unter Annahme: {payload['assumed_candidate_count']} · "
          f"realistisch: {payload['realistic_candidate_count']} · "
          f"Annahme überlebt realistische Gebühren: {payload['reduced_survives_realistic']}")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()