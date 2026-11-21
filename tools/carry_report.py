"""Term-structure report: measured VIX mode plus the commodity boundary."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from carry import report  # noqa: E402
from global_markets import WorldMarkets  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Carry/Term-Structure")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--costs", type=float, default=10.0)
    parser.add_argument("--rebalance", type=int, default=5)
    args = parser.parse_args()
    world = WorldMarkets(args.data_dir)
    payload = report(args.data_dir, world, costs_bps=args.costs, rebalance=args.rebalance)
    out = args.data_dir / "backtests" / "carry-review.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    commodity = payload["commodity"]
    print(f"Rohstoff-Curves: {commodity['status']} · {commodity.get('reason', '')}")
    vix = payload["vix"]
    if vix.get("status") == "measured":
        for window in ("full", "selection", "holdout"):
            strategy = vix[window]["strategy"]
            passive = vix[window]["passive"]
            print(f"  {window:<9} Strategie {strategy['total_pct']:>8.2f}%  "
                  f"Passiv {passive['total_pct']:>8.2f}%  DD {strategy['max_drawdown_pct']:.1f}%")
    else:
        print(f"VIX: {vix.get('status')} · {vix.get('errors')}")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
