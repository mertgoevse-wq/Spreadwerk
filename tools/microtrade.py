"""Control Spreadwerk's autonomous micro policy on the local service.

  python tools/microtrade.py --status
  python tools/microtrade.py --start
  python tools/microtrade.py --stop
  python tools/microtrade.py --kill
  python tools/microtrade.py --reset --confirm MIKRO-NEUSTART
  python tools/microtrade.py --report

The tool only talks to loopback. The service stays ``PAPER_ONLY`` and never
sends an exchange order.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:{port}"


def call(port, path, payload=None, timeout=20):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {}
    if data:
        headers = {"Content-Type": "application/json", "X-Bot-Request": "1",
                   "Origin": BASE.format(port=port)}
    request = Request(BASE.format(port=port) + path, data=data, headers=headers,
                      method="POST" if data else "GET")
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)


def wait_for_dashboard(port, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            state = call(port, "/api/state", timeout=5)
            if state.get("app") == "spreadwerk":
                return state
        except (URLError, OSError, ValueError):
            pass
        time.sleep(1.0)
    raise SystemExit(f"Dashboard auf Port {port} nicht erreichbar.")


def summary(micro):
    stats = micro.get("stats") or {}
    day = micro.get("day") or {}
    limits = micro.get("limits") or {}
    return {
        "mode": micro.get("mode"),
        "paper_only": micro.get("paper_only"),
        "order_permission": micro.get("order_permission"),
        "active": micro.get("active"),
        "halted": micro.get("halted"),
        "halt_reason": micro.get("halt_reason"),
        "entries_blocked": micro.get("entries_blocked"),
        "equity_eur": micro.get("equity_eur"),
        "realized_eur": stats.get("realized_eur"),
        "drawdown_pct": micro.get("drawdown_pct"),
        "day_pnl_pct": day.get("pnl_pct"),
        "positions": (micro.get("counts") or {}).get("open"),
        "exposure_eur": limits.get("exposure_eur"),
        "max_exposure_eur": limits.get("max_exposure_eur"),
        "trades": stats.get("trades"),
        "win_rate": stats.get("win_rate"),
        "expectancy_bps": stats.get("expectancy_bps"),
        "last_error": micro.get("last_error"),
        "state_path": micro.get("state_path"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--wait", type=float, default=120.0)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--start", action="store_true")
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--kill", action="store_true")
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--confirm", default="")
    parser.add_argument("--json", action="store_true", help="vollständige Antwort ausgeben")
    args = parser.parse_args()
    actions = [args.start, args.stop, args.kill, args.reset]
    if sum(bool(item) for item in actions) > 1:
        parser.error("Nur eine Aktion pro Aufruf.")
    wait_for_dashboard(args.port, args.wait)
    if args.start or args.stop or args.kill or args.reset:
        action = ("start" if args.start else "stop" if args.stop
                  else "kill" if args.kill else "reset")
        payload = {"action": action}
        if action == "reset":
            payload["confirm"] = args.confirm
        try:
            result = call(args.port, "/api/microtrade", payload)
        except (URLError, OSError) as exc:
            raise SystemExit(f"Mikrohandel-Aktion fehlgeschlagen: {exc}")
        micro = result.get("microtrade") or {}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(summary(micro), ensure_ascii=False, indent=2))
        return 0
    state = call(args.port, "/api/state")
    micro = (state.get("paper_live") or {}).get("microtrade") or state.get("microtrade") or {}
    if args.report:
        payload = {"summary": summary(micro), "stats": micro.get("stats"),
                   "journal": micro.get("journal"), "config": micro.get("config")}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    print(json.dumps(summary(micro), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
