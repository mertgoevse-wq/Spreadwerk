"""Start Spreadwerk's one-click paper loop on the running dashboard.

  python tools/paper_live_start.py            # wait for the port, then start
  python tools/paper_live_start.py --stop
  python tools/paper_live_start.py --status

Used by ``Spreadwerk-Paper.cmd`` and by hand. It only talks to loopback and
never reaches an exchange.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:{port}"


def call(port, path, payload=None, timeout=15):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {}
    if data:
        # The dashboard requires this marker for every state-changing call.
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
            if state.get("app") == "spreadwerk" and state.get("mode") == "PAPER_ONLY":
                return state
        except (URLError, OSError, ValueError):
            pass
        time.sleep(1.0)
    raise SystemExit(f"Dashboard auf Port {port} nicht erreichbar.")


def report(live):
    result = {
        "running": live.get("running"),
        "positions": live.get("position_count"),
        "equity_eur": live.get("equity_eur"),
        "cash_by_quote": live.get("cash_by_quote"),
        "opened_total": live.get("opened_total"),
        "closed_total": live.get("closed_total"),
        "tickets": live.get("tickets", [])[-10:],
        "coordinator": (live.get("coordinator") or {}).get("summary_de")
        if isinstance(live.get("coordinator"), dict) else None,
        "paper_only": True,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--wait", type=float, default=120.0)
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()
    if args.status:
        report(call(args.port, "/api/state")["paper_live"])
        return 0
    wait_for_dashboard(args.port, args.wait)
    action = "stop" if args.stop else "start"
    try:
        payload = call(args.port, "/api/paper-live", {"action": action})
    except (URLError, OSError) as exc:
        raise SystemExit(f"Papier-Ticks konnten nicht umgeschaltet werden: {exc}")
    report(payload["paper_live"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
