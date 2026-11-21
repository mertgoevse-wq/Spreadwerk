"""Audit the point-in-time universe and the delisted-title registry."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from global_markets import WorldMarkets  # noqa: E402
from survivorship import REGISTRY_NAME, audit_series, load_registry  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Survivorship- und Universums-Audit")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--min-bars", type=int, default=900)
    args = parser.parse_args()
    world = WorldMarkets(args.data_dir)
    data = world.dataset(min_bars=args.min_bars)
    registry = load_registry(args.data_dir / "global" / REGISTRY_NAME)
    payload = {"mode": "PAPER_ONLY", "registry": {
        "path": registry.get("path"), "exists": registry.get("exists"),
        "source": registry.get("source"), "as_of": registry.get("as_of"),
        "rejected": registry.get("rejected") or []},
        **audit_series({symbol: bars for symbol, (bars, _rules) in data.items()}, registry)}
    out = args.data_dir / "backtests" / "universe-audit.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    print(f"{payload['priced_titles']} gepreiste Titel · "
          f"{payload['delisted_registered']} delistete Titel im Register · "
          f"survivorship_complete={payload['survivorship_complete']}")
    if payload["missing_bars"]:
        print("Fehlende Reihen: " + ", ".join(row["symbol"] for row in payload["missing_bars"][:20]))
    print(payload["long_bias_warning"])
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
