"""Write-once pre-registration of the one policy that runs in forward mode.

The rule exists before the first counted trade, not after it.  The file holds
the full policy document plus the SHA-256 of its canonical JSON.  A later
``verify`` compares the live ``[microtrade]`` configuration against that
document: if a parameter moved, the registration is marked as drifted and the
run no longer counts as a test of the registered policy.

This module never promotes anything.  ``promotion_allowed`` is always false.
"""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from microtrade import MicroConfig

POLICY_ID = "microtrade-z1"
REGISTRATION_NAME = f"{POLICY_ID}.json"
HORIZON_DAYS = 30
MAX_CLOSED_TRADES = 60
MIN_CLOSED_TRADES = 10
PAPER_CAPITAL_EUR = 100.0

POLICY = {
    "id": POLICY_ID,
    "version": 1,
    "title": "Mikro-Mean-Reversion auf dem gemeinsamen Papierkonto",
    "engine": "microtrade.MicroTrader",
    "account": "paper-multi-live.db",
    "paper_only": True,
    "order_permission": False,
    "rule": {
        "signal": "z-Wert des letzten Mittelkurses gegen die letzten 20 Ticks",
        "entry": "z <= -1.5, nur bei frischem Zwei-Seiten-Kurs mit Spread <= 40 bp",
        "exit_take_profit": "120 bp über dem Einstand",
        "exit_stop": "90 bp unter dem Einstand",
        "exit_time": "900 s Haltedauer",
        "exit_mean_reversion": "z >= 0.25",
        "direction": "long-only, Quote EUR",
    },
    "size": {
        "ticket_share_of_equity": 0.02,
        "min_ticket_eur": 1.0,
        "max_ticket_eur": 25.0,
        "max_positions": 25,
        "max_per_symbol": 1,
        "max_exposure_share": 0.60,
    },
    "universe": {
        "venues": ["Kraken", "Coinbase", "Bitstamp", "Bitvavo", "Binance"],
        "quote": "EUR",
        "excluded": ["Stablecoins", "Symbole ohne frischen Zwei-Seiten-Kurs"],
        "note": "Der Motor handelt jeden zulässigen EUR-Markt, den der Dienst sieht.",
    },
    "costs": {"fee_bps_per_side": 10.0, "roundtrip_cost_bps": 20.0,
              "slippage": "kein Abschlag; Papier füllt zum gestellten Kurs"},
    "run": {
        "capital_eur": PAPER_CAPITAL_EUR,
        "horizon_days": HORIZON_DAYS,
        "max_closed_trades": MAX_CLOSED_TRADES,
        "min_closed_trades": MIN_CLOSED_TRADES,
        "end": "30 Kalendertage oder 60 geschlossene Trades, was zuerst eintritt",
    },
    "stop_rules": {
        "daily_loss_limit_pct": 3.0,
        "kill_drawdown_pct": 10.0,
        "data_gap_hours": 24,
        "consecutive_losses": 3,
        "action": "Einstiege sperren, Bestand glattstellen, keine Parameteränderung",
    },
    "benchmark": {
        "kind": "gleiche Exposition",
        "description": ("20 % des Kontos in Bitcoin, Rest Cash, auf dieselbe Kontogröße "
                        "gerechnet; nicht das ganze Konto gegen Bitcoin."),
    },
    "success": [
        "Netto nach Kosten größer als null",
        "besser als die gleiche Exposition in Bitcoin",
        "maximaler Drawdown unter 5 %",
        "mindestens 10 geschlossene Trades",
    ],
    "limits": [
        "30 Trades können einen Vorteil von 20 bp nicht sicher zeigen.",
        "Ein positives Ergebnis über wenige Trades ist kein Vorteil.",
        "Keine Echtgeld-Freigabe aus diesem Lauf.",
    ],
    "honesty": ("Vorab registriert. Der Lauf darf die Politik nicht freigeben; "
                "ein Abschluss ist Evidenz für eine Prüfung, kein Ordersignal."),
}


def _now(now=None) -> datetime:
    return now or datetime.now(UTC)


def _as_datetime(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        moment = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def registration_path(data_dir) -> Path:
    return Path(data_dir) / "preregistration" / REGISTRATION_NAME


def effective_parameters(settings=None) -> dict:
    """The parameters the service really runs, defaults included."""
    mapping = {}
    if isinstance(settings, dict):
        raw = settings.get("microtrade")
        if isinstance(raw, dict):
            mapping = {key: value for key, value in raw.items() if key != "autostart"}
    return MicroConfig.from_mapping(mapping).view()


def policy_document(settings=None) -> dict:
    document = json.loads(json.dumps(POLICY))
    document["parameters"] = effective_parameters(settings)
    return document


def canonical(document) -> bytes:
    return json.dumps(document, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def digest(document) -> str:
    return hashlib.sha256(canonical(document)).hexdigest()


def load_registration(data_dir) -> dict | None:
    try:
        payload = json.loads(registration_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def register(data_dir, *, settings=None, settings_path=None, started_at=None,
             now=None) -> dict:
    """Create the registration once.  A second call returns the first one."""
    existing = load_registration(data_dir)
    if existing is not None:
        return {"created": False, "registration": existing}
    if settings is None and settings_path is not None:
        import tomllib

        with Path(settings_path).open("rb") as handle:
            settings = tomllib.load(handle)
    document = policy_document(settings)
    moment = _now(now)
    payload = {
        "document": document,
        "hash": digest(document),
        "hash_algorithm": "sha256",
        "registered_at": moment.isoformat(timespec="seconds"),
        "started_at": (_as_datetime(started_at) or moment).isoformat(timespec="seconds"),
        "locked": True,
    }
    target = registration_path(data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = target.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(target)
    return {"created": True, "registration": payload}


def verify(data_dir, *, settings=None, settings_path=None) -> dict:
    """Check integrity of the file and drift of the live configuration."""
    payload = load_registration(data_dir)
    if payload is None:
        return {"registered": False, "verified": False, "mismatches": [],
                "reason": "Keine Vorab-Registrierung vorhanden."}
    document = payload.get("document")
    if not isinstance(document, dict):
        return {"registered": True, "verified": False, "mismatches": [],
                "reason": "Registrierung ohne Dokument."}
    problems = []
    stored = str(payload.get("hash") or "")
    actual = digest(document)
    if stored != actual:
        problems.append("Datei-Hash stimmt nicht zum Dokument.")
    if settings is None and settings_path is not None:
        import tomllib

        with Path(settings_path).open("rb") as handle:
            settings = tomllib.load(handle)
    live = effective_parameters(settings)
    registered = document.get("parameters") or {}
    mismatches = [key for key in sorted(set(live) | set(registered))
                  if live.get(key) != registered.get(key)]
    if mismatches:
        problems.append("Konfiguration weicht ab: " + ", ".join(mismatches) + ".")
    return {
        "registered": True,
        "verified": not problems,
        "hash_matches": stored == actual,
        "mismatches": mismatches,
        "reason": " ".join(problems) if problems else "Registrierung unverändert.",
    }


def status(data_dir, *, settings=None, settings_path=None, now=None) -> dict:
    payload = load_registration(data_dir)
    if payload is None:
        return {"registered": False, "id": POLICY_ID,
                "path": str(registration_path(data_dir)),
                "reason": "Noch nicht registriert."}
    document = payload.get("document") or {}
    moment = _now(now)
    started = _as_datetime(payload.get("started_at")) or moment
    horizon = int((document.get("run") or {}).get("horizon_days") or HORIZON_DAYS)
    ends = started + timedelta(days=horizon)
    verdict = verify(data_dir, settings=settings, settings_path=settings_path)
    closed = _closed_trades(data_dir)
    return {
        "registered": True,
        "id": document.get("id") or POLICY_ID,
        "title": document.get("title"),
        "hash": payload.get("hash"),
        "hash_algorithm": payload.get("hash_algorithm", "sha256"),
        "registered_at": payload.get("registered_at"),
        "started_at": started.isoformat(timespec="seconds"),
        "ends_at": ends.isoformat(timespec="seconds"),
        "days_elapsed": max(0, (moment - started).days),
        "days_remaining": max(0, (ends - moment).days),
        "closed_trades": closed["policy"],
        "inherited_trades": closed["inherited"],
        "min_closed_trades": int((document.get("run") or {}).get("min_closed_trades") or MIN_CLOSED_TRADES),
        "max_closed_trades": int((document.get("run") or {}).get("max_closed_trades") or MAX_CLOSED_TRADES),
        "verified": verdict["verified"],
        "mismatches": verdict["mismatches"],
        "reason": verdict["reason"],
        "path": str(registration_path(data_dir)),
        "promotion_allowed": False,
    }


def _closed_trades(data_dir) -> dict:
    """Count policy trades separately from inherited 1-EUR tickets.

    Adopted positions are closed through the same engine, but they were not
    opened by the registered rule.  Counting them would end the run by a trade
    limit in its first minutes and would credit the policy with old noise.
    """
    path = Path(data_dir) / "microtrade-state.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"policy": 0, "inherited": 0}
    journal = payload.get("journal")
    if not isinstance(journal, list):
        return {"policy": 0, "inherited": 0}
    inherited = sum(1 for row in journal if isinstance(row, dict) and row.get("adopted"))
    return {"policy": len(journal) - inherited, "inherited": inherited}


def main():
    import argparse
    import sys

    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    parser = argparse.ArgumentParser(description="Vorab-Registrierung der Mikro-Politik")
    parser.add_argument("--data-dir", type=Path, default=root / "data")
    parser.add_argument("--config", type=Path, default=root / "config.toml")
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.register:
        result = register(args.data_dir, settings_path=args.config)
        payload = status(args.data_dir, settings_path=args.config)
        print("Neu registriert." if result["created"] else "Bereits registriert; Datei unverändert.")
    else:
        payload = status(args.data_dir, settings_path=args.config)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return
    if not payload.get("registered"):
        print(payload.get("reason") or "Nicht registriert.")
        return
    print(f"Politik {payload['id']} · registriert {payload['registered_at']}")
    print(f"Hash {payload['hash']} ({payload['hash_algorithm']})")
    print(f"Lauf {payload['started_at']} bis {payload['ends_at']} · "
          f"{payload['closed_trades']}/{payload['min_closed_trades']} Trades")
    print(f"Prüfung: {'unverändert' if payload['verified'] else payload['reason']}")


if __name__ == "__main__":
    main()
