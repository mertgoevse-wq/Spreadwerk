"""Measure a market-specific news gate on the local GDELT archive."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from execution_reality import execution_costs  # noqa: E402
from global_markets import BY_SYMBOL, WorldMarkets  # noqa: E402
from news_gate import review  # noqa: E402
from tools.global_backtest import prepared_dataset  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Marktspezifisches News-Gate")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--family", default="momentum")
    args = parser.parse_args()
    from cost_calibration import apply_to_execution
    apply_to_execution(args.data_dir)
    world = WorldMarkets(args.data_dir)
    data = prepared_dataset(world, min_bars=900, execution=True)
    costs = {symbol: execution_costs(BY_SYMBOL[symbol], bars)
             for symbol, (bars, _rules) in data.items() if symbol in BY_SYMBOL}
    payload = review(args.data_dir, data, family=args.family, costs_by_symbol=costs)
    out = args.data_dir / "backtests" / "news-gate.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    print(f"{payload['articles']} Artikel · {payload['evaluated']} Märkte bewertet · "
          f"{payload['insufficient']} ohne genug Abdeckung")
    for row in payload["rows"][:8]:
        print(f"  {row['name'][:20]:<21}{row['matched_articles']:>4} Artikel  "
              f"blockiert {row['blocked']:>2}  Basis {row['base_ending_eur']:.2f} €  "
              f"Gate {row['gated_ending_eur']:.2f} €")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
