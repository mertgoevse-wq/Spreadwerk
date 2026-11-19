"""Print the broad spot universe and a paper research budget split.

  python tools/broad_scan.py --budget 1000 --limit 50
  python tools/broad_scan.py --budget 1000 --limit 20 --paper
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from broad_universe import allocate, snapshot  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budget", type=float, default=1000.0)
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--paper", action="store_true", help="only native EUR markets")
    parser.add_argument("--all", action="store_true", help="print every selected market")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    payload = snapshot(args.data_dir, force=True)
    summary = payload["summary"]
    print(f"scan {summary['scanned']} · eligible {summary['eligible']} · "
          f"EUR {summary['by_quote'].get('EUR', 0)} · USDT {summary['by_quote'].get('USDT', 0)} · "
          f"USDC {summary['by_quote'].get('USDC', 0)} · paper {summary['paper_eligible']}")
    for row in payload["markets"][:None if args.all else 10]:
        print(f"{row['pair']:14} {row['quote']:4} {row['price_eur']:>14.6f} EUR "
              f"vol {row['volume_eur']:>14,.0f}  {row['execution']}")
    plan = allocate(payload, args.budget, max_markets=args.limit, paper_only=args.paper)
    print(f"\nbudget {plan['budget_eur']:.2f} · deployed {plan['deployed_eur']:.2f} · "
          f"cash {plan['cash_eur']:.2f} · positions {len(plan['allocations'])}")
    for row in plan["allocations"][:20]:
        print(f"{row['pair']:14} {row['amount_eur']:>9.2f} EUR  {row['execution']}")


if __name__ == "__main__":
    main()
