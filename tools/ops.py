"""Command line for service operations (autostart, watchdog, status)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import service_ops as ops  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Spreadwerk-Dienst betreiben (nur Papier)")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--port", type=int, default=ops.PORT)
    parser.add_argument("--status", action="store_true", help="Dienst, Tick, Registrierung")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--doctor", action="store_true", help="Vorflugprüfungen")
    parser.add_argument("--install-autostart", action="store_true")
    parser.add_argument("--remove-autostart", action="store_true")
    parser.add_argument("--start", action="store_true", help="Dienst einmal starten")
    parser.add_argument("--stop", action="store_true", help="Dienst und Watchdog beenden")
    parser.add_argument("--watch", action="store_true", help="Watchdog im Vordergrund")
    parser.add_argument("--clear-lock", action="store_true")
    args = parser.parse_args(argv)

    if args.install_autostart:
        payload = ops.install_autostart(data_dir=args.data_dir)
        print(f"Autostart eingerichtet: {payload['path']}")
        print(f"Hash {payload['hash']}")
        return 0
    if args.remove_autostart:
        payload = ops.remove_autostart(data_dir=args.data_dir)
        print(f"Autostart entfernt: {payload['path']}" if payload["removed"]
              else f"Kein Autostart-Eintrag gefunden: {payload['path']}")
        return 0
    if args.start:
        if ops.health(args.port) is not None:
            print(f"Dienst läuft bereits auf Port {args.port}.")
            return 0
        ops.clear_stale_lock(args.data_dir)
        process = ops.start_service(data_dir=args.data_dir, port=args.port)
        print(f"Dienst gestartet · PID {process.pid}")
        return 0
    if args.stop:
        ops.request_stop(args.data_dir)
        payload = ops.stop_service(args.data_dir, port=args.port)
        print("Dienst gestoppt." if payload["stopped"] else "Dienst war nicht erreichbar.")
        return 0
    if args.clear_lock:
        print("Sperrdatei entfernt." if ops.clear_stale_lock(args.data_dir)
              else "Keine verwaiste Sperrdatei.")
        return 0
    if args.watch:
        return ops.watch(data_dir=args.data_dir, port=args.port)
    if args.doctor:
        checks = ops.doctor(data_dir=args.data_dir, port=args.port)
        for row in checks:
            print(f"[{'ok' if row['ok'] else 'FEHLER'}] {row['check']}: {row['detail']}")
        return 0 if all(row["ok"] for row in checks) else 1

    payload = ops.status(data_dir=args.data_dir, port=args.port)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return 0
    service = payload["service"]
    print(f"Spreadwerk {payload['version']} · {payload['checked_at']}")
    print(f"Dienst: {'läuft' if service['running'] else 'aus'} · Port {payload['port']}")
    if service["health"]:
        beat = service["health"]
        print(f"Antwort: Version {beat.get('version')} · {beat.get('mode')} · "
              f"seit {beat.get('started_at')}")
    print(f"Letzter Tick: {payload['last_tick'] or 'unbekannt'} "
          f"({payload['last_tick_age_s'] if payload['last_tick_age_s'] is not None else '?'} s alt)")
    watch = payload["watchdog"]
    print(f"Watchdog: {'läuft' if watch['running'] else 'aus'} · "
          f"Herzschlag {watch['age_s'] if watch['age_s'] is not None else '–'} s")
    auto = payload["autostart"]
    print(f"Autostart: {'eingerichtet' if auto['installed'] else 'aus'} · {auto['path']}")
    reg = payload["preregistration"]
    if reg.get("registered"):
        print(f"Politik {reg['id']} · Hash {reg['hash']}")
        print(f"Registriert {reg['registered_at']} · Lauf bis {reg['ends_at']} · "
              f"{reg['closed_trades']}/{reg['min_closed_trades']} Politik-Trades · "
              f"{reg.get('inherited_trades', 0)} Alttickets")
        print(f"Lauf: {reg['state']} · {reg['net_pnl_eur']} € netto · "
              f"Erwartung {reg['expectancy_bps']} bp · DD {reg['max_drawdown_pct']} % · "
              f"{reg['consecutive_losses']} Verluste in Folge")
        print(f"Prüfung: {'unverändert' if reg['verified'] else reg['reason']}")
    else:
        print("Politik: nicht registriert")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
