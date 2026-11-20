"""Connect the multi-quote paper account to the running live quote stream.

  python tools/multi_quote_live.py --once --budget 100
  python tools/multi_quote_live.py --loop 15 --budget 100

Every tick reads ``GET /api/state``, turns the best bid/ask of each live venue
market into one small EUR ticket, and executes it in ``data/paper-multi-live.db``.
Positions are separate EUR/USDT/USDC paper inventory. No exchange order exists.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from multi_quote_live import LiveMultiQuote  # noqa: E402
from multi_quote_paper import MultiQuotePaper  # noqa: E402

STATE = "http://127.0.0.1:{port}/api/state"
DB = ROOT / "data" / "paper-multi-live.db"


def load_state(port):
    try:
        with urlopen(STATE.format(port=port), timeout=10) as response:
            payload = json.loads(response.read())
    except (URLError, OSError, ValueError) as exc:
        raise SystemExit(f"Dashboard auf Port {port} nicht erreichbar: {exc}")
    if payload.get("app") != "spreadwerk" or payload.get("mode") != "PAPER_ONLY":
        raise SystemExit("Unerwartete Anwendung oder Modus. Es wird nichts ausgeführt.")
    return payload


def prices_from(state):
    """Map ``venue:symbol`` to mid price; EUR is the only quoted currency live."""
    prices = {}
    for quote in state.get("quotes") or ():
        if not isinstance(quote, dict):
            continue
        venue, symbol = quote.get("venue"), quote.get("symbol")
        bid, ask = quote.get("bid"), quote.get("ask")
        if not (isinstance(venue, str) and isinstance(symbol, str)):
            continue
        if not (isinstance(bid, (int, float)) and isinstance(ask, (int, float)) and bid > 0 and ask >= bid):
            continue
        prices[f"{venue}:{symbol}"] = (float(bid) + float(ask)) / 2
    return prices


def run_tick(live, state):
    prices = prices_from(state)
    for market, price in prices.items():
        symbol = market.split(":", 1)[1]
        live.watch_market(market, "EUR", symbol, price, score=1.0)
    return live.tick(prices)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--budget", type=float, default=100.0)
    parser.add_argument("--max-positions", type=int, default=50)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--loop", type=float, default=0.0, help="Sekunden zwischen Ticks")
    parser.add_argument("--reset", action="store_true", help="Papierdatenbank neu beginnen")
    args = parser.parse_args()
    if args.reset:
        DB.unlink(missing_ok=True)
    account = MultiQuotePaper(DB, fee_bps=10)
    live = LiveMultiQuote(account, budget_eur=args.budget, max_positions=args.max_positions,
                          max_share=0.02, min_ticket=1.0)
    funded = live.fund(args.budget)
    print(json.dumps({"funded": funded, "db": str(DB), "paper_only": True}, ensure_ascii=False))
    while True:
        state = load_state(args.port)
        report = run_tick(live, state)
        print(json.dumps(report, ensure_ascii=False))
        if args.once or args.loop <= 0:
            break
        time.sleep(max(1.0, args.loop))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
