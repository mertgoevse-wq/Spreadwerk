"""Pooled meta-labeling gate per strategy family."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from time import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from execution_reality import execution_costs  # noqa: E402
from global_markets import BY_SYMBOL, WorldMarkets  # noqa: E402
from meta_labeling import pooled_gate  # noqa: E402
from tools.global_backtest import prepared_dataset  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Gepooltes Meta-Labeling je Familie")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--min-markets", type=int, default=3)
    parser.add_argument("--max-families", type=int, default=6)
    args = parser.parse_args()
    world = WorldMarkets(args.data_dir)
    data = prepared_dataset(world, min_bars=900, execution=True)
    try:
        source = json.loads((args.data_dir / "backtests" / "world-latest.json")
                            .read_text(encoding="utf-8"))
        selected = {row["symbol"]: row["best"]["family"]
                    for row in source.get("markets", ()) if row.get("best")}
    except (OSError, ValueError, KeyError):
        selected = {}
    grouped = {}
    for symbol in data:
        family = selected.get(symbol)
        if family:
            grouped.setdefault(family, []).append(symbol)
    ranked = sorted(grouped.items(), key=lambda item: len(item[1]), reverse=True)
    ranked = [(family, symbols) for family, symbols in ranked
              if len(symbols) >= args.min_markets][:args.max_families]
    rows, started = [], time()
    for family, symbols in ranked:
        dataset = {symbol: data[symbol] for symbol in symbols}
        costs = {symbol: execution_costs(BY_SYMBOL[symbol], data[symbol][0])
                 for symbol in symbols if symbol in BY_SYMBOL}
        result = pooled_gate(dataset, family, folds=3, costs_by_symbol=costs)
        result["markets"] = symbols
        rows.append(result)
        print(f"  {family:<16}{len(symbols):>3} Märkte  {result['status']:<22}"
              f"Basis {result.get('base_ending_eur')} · Gate {result.get('gated_ending_eur')}",
              flush=True)
    payload = {"mode": "PAPER_ONLY", "families": len(rows),
               "duration_s": round(time() - started, 2),
               "improved": [row["family"] for row in rows if row.get("improved")],
               "rows": rows,
               "note": ("Gepooltes Training über Märkte derselben Familie; jede "
                        "Trainingszeile löst vor ihrem Testfenster auf. Kein Orderrecht.")}
    out = args.data_dir / "backtests" / "meta-pooled.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    print(f"{len(rows)} Familien · {len(payload['improved'])} verbessert · {out}")


if __name__ == "__main__":
    main()
