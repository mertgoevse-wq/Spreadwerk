"""Watchdog entry point.  Started at login by the autostart entry."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import service_ops as ops  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Spreadwerk-Watchdog (nur Papier)")
    parser.add_argument("--loop", action="store_true", help="dauerhaft überwachen")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--port", type=int, default=ops.PORT)
    parser.add_argument("--interval", type=float, default=ops.WATCH_INTERVAL)
    args = parser.parse_args(argv)
    if not args.loop:
        payload = ops.status(data_dir=args.data_dir, port=args.port)
        print(f"Dienst: {'läuft' if payload['service']['running'] else 'aus'} · "
              f"letzter Tick {payload['last_tick']}")
        return 0
    return ops.watch(data_dir=args.data_dir, port=args.port, interval=args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
