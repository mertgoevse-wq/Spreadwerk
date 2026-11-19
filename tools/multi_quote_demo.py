"""Run a paper-only multi-quote allocation against the live broad universe.

  python tools/multi_quote_demo.py --budget 1000 --limit 20 --reset

It funds each quote balance separately, buys one small position per market and
prints the EUR mark-to-market snapshot. No exchange order is sent.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from broad_universe import snapshot  # noqa: E402
from multi_quote_paper import MultiQuotePaper, split_budget  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--budget", type=float, default=1000.0)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "paper-multi-demo.db")
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    if args.reset and args.db.exists():
        args.db.unlink()
    universe = snapshot(ROOT / "data", force=True)
    fx = universe["summary"]["fx"]
    plan = split_budget(args.budget, universe["markets"], max_positions=args.limit, max_share=0.05)
    book = MultiQuotePaper(args.db, fee_bps=10, fx=fx)
    totals = {}
    for row in plan["allocations"]:
        totals[row["quote"]] = totals.get(row["quote"], 0.0) + row["amount_eur"]
    for quote, amount_eur in totals.items():
        book.deposit(quote, amount_eur / fx[quote])
    prices = {}
    for row in plan["allocations"]:
        market = next(item for item in universe["markets"] if item["pair"] == row["market"])
        price_quote = market["price_eur"] / fx[row["quote"]]
        book.buy(row["market"], row["quote"], row["symbol"], row["amount_eur"], price_quote)
        prices[row["market"]] = price_quote
    state = book.snapshot(prices)
    print(f"markets={len(plan['allocations'])} deployed={plan['deployed_eur']:.2f} EUR "
          f"cash={plan['cash_eur']:.2f} EUR equity={state['equity_eur']:.2f} EUR")
    print("cash_by_quote", {key: round(value, 4) for key, value in state["cash_by_quote"].items()})
    for row in state["positions"]:
        print(f"{row['market']:14} {row['quote']:4} {row['value_eur']:8.2f} EUR")


if __name__ == "__main__":
    main()
