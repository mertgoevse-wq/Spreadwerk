"""Fail-closed live-readiness safety gate and capital limits configuration."""
import json
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock


CONFIRM_PHRASE = "ECHTGELD-FREIGABE"
_DEFAULT_CONFIG = {
    "budget_eur": 25.0,
    "max_coin_share": 0.40,
    "reserve_share": 0.20,
    "max_daily_loss_eur": 5.0,
    "armed": False,
    "kill_switch_tripped": False,
}


def _finite_number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) else None


def _validated_range(value, label, minimum, maximum):
    number = _finite_number(value)
    if number is None or not minimum <= number <= maximum:
        raise ValueError(f"{label} muss zwischen {minimum} und {maximum} liegen.")
    return number


class LiveGate:
    """Persist capital risk limits and evaluate the 5-gate paper-to-live checklist."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "live_gate.json"
        self.lock = RLock()
        self.config = dict(_DEFAULT_CONFIG)
        self._load()

    def _load(self):
        if not self.path.is_file():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(payload, dict):
            return
        config = dict(_DEFAULT_CONFIG)
        validators = (
            ("budget_eur", "Budget (EUR)", 10.0, 100_000.0, 2),
            ("max_coin_share", "Maximaler Coin-Anteil", 0.10, 1.0, 4),
            ("reserve_share", "Reserve-Anteil", 0.05, 0.90, 4),
            ("max_daily_loss_eur", "Max. Tagesverlust (EUR)", 1.0, 100_000.0, 2),
        )
        for key, label, low, high, digits in validators:
            if key in payload:
                try:
                    config[key] = round(_validated_range(payload[key], label, low, high), digits)
                except ValueError:
                    pass
        if isinstance(payload.get("armed"), bool):
            config["armed"] = payload["armed"]
        if isinstance(payload.get("kill_switch_tripped"), bool):
            config["kill_switch_tripped"] = payload["kill_switch_tripped"]
        self.config = config

    def _save(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(self.config, ensure_ascii=False, indent=2, allow_nan=False)
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=self.data_dir, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
        try:
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def update_config(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("Konfiguration muss ein JSON-Objekt sein.")
        allowed = {"budget_eur", "max_coin_share", "reserve_share", "max_daily_loss_eur"}
        unknown = set(data) - allowed
        if unknown:
            raise ValueError(f"Unbekannte Konfigurationsfelder: {', '.join(sorted(unknown))}")
        with self.lock:
            updated = dict(self.config)
            if "budget_eur" in data:
                updated["budget_eur"] = round(_validated_range(data["budget_eur"], "Budget (EUR)", 10.0, 100_000.0), 2)
            if "max_coin_share" in data:
                updated["max_coin_share"] = round(
                    _validated_range(data["max_coin_share"], "Maximaler Coin-Anteil", 0.10, 1.0), 4,
                )
            if "reserve_share" in data:
                updated["reserve_share"] = round(
                    _validated_range(data["reserve_share"], "Reserve-Anteil", 0.05, 0.90), 4,
                )
            if "max_daily_loss_eur" in data:
                updated["max_daily_loss_eur"] = round(
                    _validated_range(data["max_daily_loss_eur"], "Max. Tagesverlust (EUR)", 1.0, 100_000.0), 2,
                )
            self.config = updated
            self._save()
            return dict(self.config)

    def evaluate(self, strategy_snapshot, qualification_snapshot, account_snapshot) -> dict:
        strategy = strategy_snapshot if isinstance(strategy_snapshot, dict) else {}
        history = strategy.get("history") if isinstance(strategy.get("history"), dict) else {}
        ledger = history.get("ledger") if isinstance(history.get("ledger"), list) else []
        report = history.get("report") if isinstance(history.get("report"), dict) else {}

        qual = qualification_snapshot if isinstance(qualification_snapshot, dict) else {}
        qual_stats = qual.get("stats") if isinstance(qual.get("stats"), dict) else {}
        account = account_snapshot if isinstance(account_snapshot, dict) else {}

        verified_runs = sum(
            1 for entry in ledger
            if isinstance(entry, dict)
            and isinstance(entry.get("cleanup"), dict)
            and entry["cleanup"].get("verified") is True
        )
        gate_runs = verified_runs >= 3

        gate_wf = report.get("qualified") is True

        closed_cycles = int(qual_stats.get("closed_cycles") or 0)
        closed_net = _finite_number(qual_stats.get("closed_cycle_net_eur")) or 0.0
        advantage = _finite_number(qual.get("advantage_eur")) or 0.0
        gate_cycles = closed_cycles >= 5 and closed_net > 0.0 and advantage > 0.0

        drawdown_pct = _finite_number(account.get("max_drawdown_pct"))
        drawdown_val = drawdown_pct if drawdown_pct is not None else 0.0
        gate_drawdown = drawdown_val < 5.0

        with self.lock:
            config = dict(self.config)

        live_ready = gate_runs and gate_wf and gate_cycles and gate_drawdown
        gate_manual = bool(config.get("armed") is True and not config.get("kill_switch_tripped"))
        armed = False if (not live_ready or config.get("kill_switch_tripped")) else bool(config.get("armed"))

        gates = [
            {
                "id": "min_training_runs",
                "label": "Mindestens 3 verifizierte Trainingsläufe",
                "passed": gate_runs,
                "detail": f"{verified_runs}/3 verifizierte Läufe im Trainings-Register",
            },
            {
                "id": "walk_forward_qualified",
                "label": "Walk-Forward ML-Qualifikation bestanden",
                "passed": gate_wf,
                "detail": "Mindestens 1 Markt qualifiziert" if gate_wf else "Noch kein Markt walk-forward qualifiziert",
            },
            {
                "id": "forward_paper_cycles",
                "label": "Vorwärts-Prüfkonto mit >= 5 positiven Umläufen",
                "passed": gate_cycles,
                "detail": f"{closed_cycles}/5 Umläufe · Netto {closed_net:.2f} € · Vorteil {advantage:.2f} €",
            },
            {
                "id": "drawdown_within_limit",
                "label": "Maximaler Drawdown unter 5,0 %",
                "passed": gate_drawdown,
                "detail": f"Aktuell {drawdown_val:.2f} % (Limit < 5,00 %)",
            },
            {
                "id": "manual_unlock_and_limits",
                "label": "Manuelle Bestätigung & aktiver Kill-Switch-Status",
                "passed": gate_manual,
                "detail": (
                    "Kill-Switch ausgelöst"
                    if config.get("kill_switch_tripped")
                    else ("Manuell freigeschaltet (PAPER_ONLY)" if gate_manual else "Gesperrt · manuelle Bestätigung ausstehend")
                ),
            },
        ]

        status_label = (
            "QUALIFIZIERT · BEREIT (PAPER_ONLY)"
            if (live_ready and armed)
            else "GESPERRT · SPIELGELD-TRAINING AKTIV"
        )
        return {
            "mode": "PAPER_ONLY",
            "live_ready": live_ready,
            "armed": armed,
            "status_label": status_label,
            "gates": gates,
            "config": config,
        }

    def set_armed(
        self,
        armed: bool,
        confirm: str,
        strategy_snapshot,
        qualification_snapshot,
        account_snapshot,
    ) -> tuple[int, dict]:
        if type(armed) is not bool:
            return 400, {
                "message": "Ungültiger Wert für armed (bool erforderlich).",
                "live_gate": self.evaluate(strategy_snapshot, qualification_snapshot, account_snapshot),
            }
        with self.lock:
            if armed is False:
                self.config["armed"] = False
                self._save()
                return 200, self.evaluate(strategy_snapshot, qualification_snapshot, account_snapshot)

            snapshot = self.evaluate(strategy_snapshot, qualification_snapshot, account_snapshot)
            if not snapshot["live_ready"]:
                self.config["armed"] = False
                self._save()
                return 409, {
                    "message": "Freigabe verweigert: Noch nicht alle 4 Paper-Schutzkriterien erfüllt.",
                    "live_gate": self.evaluate(strategy_snapshot, qualification_snapshot, account_snapshot),
                }
            if confirm != CONFIRM_PHRASE:
                self.config["armed"] = False
                self._save()
                return 409, {
                    "message": f"Freigabe verweigert: Exakte Bestätigung '{CONFIRM_PHRASE}' erforderlich.",
                    "live_gate": self.evaluate(strategy_snapshot, qualification_snapshot, account_snapshot),
                }
            if self.config.get("kill_switch_tripped"):
                self.config["armed"] = False
                self._save()
                return 409, {
                    "message": "Freigabe verweigert: Kill-Switch ist ausgelöst.",
                    "live_gate": self.evaluate(strategy_snapshot, qualification_snapshot, account_snapshot),
                }

            self.config["armed"] = True
            self._save()
            return 200, self.evaluate(strategy_snapshot, qualification_snapshot, account_snapshot)
