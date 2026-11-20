"""Test one EUR budget across active Bitvavo listings or a named subset."""
import argparse
import json
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mass_data import discover_plans, fetch_market
from walk_forward import evaluate_basket


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--budget", type=float, default=250.0)
    parser.add_argument("--symbols", nargs="+")
    parser.add_argument("--end", type=date.fromisoformat, default=datetime.now(UTC).date())
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    if args.end > datetime.now(UTC).date():
        parser.error("--end muss ein abgeschlossener UTC-Tagesrand sein.")
    cutoff = args.end - timedelta(days=60)
    start = cutoff - timedelta(days=200)
    discovery = discover_plans(symbols=args.symbols, venues=("Bitvavo",))
    plans = [plan for plan in discovery.plans if plan.rules is not None]
    if not plans:
        parser.exit(1, "Keine öffentlichen EUR-Märkte mit Mindestordern gefunden.\n")
    markets = {}
    for index, plan in enumerate(plans, 1):
        source = fetch_market(plan, start=start, end=args.end)
        markets[plan.key] = source.bars, source.rules
        if index == len(plans) or index % 10 == 0:
            print(f"{index}/{len(plans)} Märkte geladen", flush=True)
    report = evaluate_basket(markets, budget=args.budget,
                             cutoff=int(datetime.combine(cutoff, time.min, UTC).timestamp()),
                             end=int(datetime.combine(args.end, time.min, UTC).timestamp()))
    report["universe"] = "Bitvavo EUR · heute gelistet"
    report["published_at"] = datetime.now(UTC).isoformat()
    args.data_dir.mkdir(parents=True, exist_ok=True)
    path = args.data_dir / "basket_backtest.json"
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(path)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
