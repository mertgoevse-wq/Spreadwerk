"""Lag scan for session lead-lag, with costs and FDR control."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from global_markets import WorldMarkets  # noqa: E402
from leadlag import ALPHA, scan  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Lead-Lag mit Lag-Scan und Kostenregel")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--lags", default="0,1")
    args = parser.parse_args()
    lags = tuple(int(value) for value in args.lags.split(",") if value.strip())
    world = WorldMarkets(args.data_dir)
    data = world.dataset(min_bars=900)
    rows, correction = scan(world, data, lags=lags)
    payload = {"mode": "PAPER_ONLY", "source": "Yahoo-Tagesdaten",
               "lags": list(lags), "alpha": ALPHA, "tests": correction["tests"],
               "rejected": len(correction["rejected"]),
               "passed": [f"{row['symbol']}@{row['lag_sessions']}" for row in rows
                          if row["rule"]["passed"]],
               "rows": rows,
               "note": ("Regel: Vorzeichen des auf 60 % gefitteten Beta, Handel im "
                        "letzten 40-%-Fenster, Kosten je Positionswechsel. Kein Orderrecht.")}
    out = args.data_dir / "backtests" / "leadlag-scan.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    print(f"{len(rows)} Tests · {len(payload['passed'])} nach FDR und Kosten bestanden")
    for row in rows[:10]:
        rule = row["rule"]
        print(f"  {row['name'][:20]:<21} lag {row['lag_sessions']}  "
              f"Treffer {rule['hit_rate']:.1%}  netto {rule['mean_net_bps']:+.1f} bp  "
              f"q {rule['q_value']:.2f}")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
