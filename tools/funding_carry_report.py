"""Run the crypto funding/basis carry review and write one JSON report."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from funding_carry import review  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Crypto Funding/Basis Carry")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--costs", type=float, default=10.0,
                        help="Fee in Basispunkten je Leg und Seite")
    parser.add_argument("--hold-days", type=int, default=14)
    parser.add_argument("--lookback-days", type=int, default=5)
    parser.add_argument("--entry-bps", type=float, default=0.5)
    args = parser.parse_args()
    payload = review(
        args.data_dir, refresh=args.refresh, costs_bps=args.costs,
        hold_days=args.hold_days, lookback_days=args.lookback_days,
        entry_bps=args.entry_bps,
    )
    out = args.data_dir / "backtests" / "funding-carry.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    pending.replace(out)
    print(f"{payload['status']} · {payload['measured']} Märkte · "
          f"{payload['candidate_count']} Kandidaten")
    for result in payload["results"]:
        full, holdout = result.get("full") or {}, result.get("holdout") or {}
        print(f"  {result['symbol']:<8} {result.get('status'):<17} "
              f"Trades {full.get('trades', 0):>2} · "
              f"Mittel {full.get('mean_net_pct')} % · "
              f"Brutto {result.get('gross_full_mean_net_pct')} % · "
              f"Kostenbudget {result.get('cost_headroom_bps_per_leg_side')} bp/Leg · "
              f"Holdout {holdout.get('mean_net_pct')} % · "
              f"Kandidat {result.get('candidate')}")
    if payload["errors"]:
        print("  Fehler: " + ", ".join(payload["errors"]))
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
