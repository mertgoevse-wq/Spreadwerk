"""Run the cross-sectional funding-carry test and write one JSON report."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from funding_cross_section import review_cross_section  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Cross-Sectional Funding Carry")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--costs", type=float, default=10.0)
    parser.add_argument("--hold-days", type=int, default=14)
    parser.add_argument("--lookback-days", type=int, default=5)
    parser.add_argument("--entry-bps", type=float, default=0.5)
    parser.add_argument("--borrow-bps", type=float, default=100.0,
                        help="Spot-Borrow in Basispunkten p. a.")
    args = parser.parse_args()
    payload = review_cross_section(
        args.data_dir, refresh=args.refresh, costs_bps=args.costs,
        hold_days=args.hold_days, lookback_days=args.lookback_days,
        entry_bps=args.entry_bps, borrow_bps_annual=args.borrow_bps,
    )
    out = args.data_dir / "backtests" / "funding-cross-section.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    pending.replace(out)
    full = payload.get("full") or {}
    holdout = payload.get("holdout") or {}
    print(f"{payload['status']} · {payload.get('markets', 0)} Märkte · "
          f"Trades {full.get('trades', 0)} · "
          f"Mittel {full.get('mean_net_pct')} % · "
          f"Holdout {holdout.get('mean_net_pct')} % · "
          f"Kandidat {payload.get('candidate')}")
    if payload.get("errors"):
        print("  Fehler: " + ", ".join(payload["errors"]))
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()