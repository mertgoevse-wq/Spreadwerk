"""Show or create the execution-cost calibration."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from cost_calibration import (apply_to_execution, calibrate_binance, calibrate_fills,
                              calibrate_quotes, report, save_calibration)


def _rows(path):
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return payload.get("quotes") if isinstance(payload, dict) else payload


def main():
    parser = argparse.ArgumentParser(description="Kostenmodell kalibrieren")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--binance", action="store_true",
                        help="Krypto-Halbs-Spread aus dem öffentlichen EUR-Buch messen")
    parser.add_argument("--quotes", type=Path, default=None)
    parser.add_argument("--fills", type=Path, default=None)
    parser.add_argument("--samples", type=int, default=3)
    args = parser.parse_args()
    created = None
    if args.binance:
        calibration = calibrate_binance(samples=args.samples)
        created = save_calibration(args.data_dir, calibration,
                                   source="binance-eur-bookticker-snapshot")
    elif args.quotes:
        calibration = calibrate_quotes(_rows(args.quotes))
        created = save_calibration(args.data_dir, calibration, source=str(args.quotes))
    elif args.fills:
        calibration = calibrate_fills(_rows(args.fills))
        created = save_calibration(args.data_dir, calibration, source=str(args.fills))
    if created:
        print(f"Kalibrierung gespeichert: {created}")
    activation = apply_to_execution(args.data_dir)
    payload = {"activation": activation, "report": report(args.data_dir)}
    out = args.data_dir / "backtests" / "cost-report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    print(f"Aktiv: {activation['active']} · Quelle {activation['source']}")
    for category, spread in activation["spreads_bps"].items():
        print(f"  {category:<14}{spread:>7.2f} bp")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
