"""Versioning, reference freezing and rollback rules for retraining.

A candidate model is never swapped into execution automatically. This module
only answers two questions with evidence:

1. Is a bounded retraining due (new data or measurable drift)?
2. Is the candidate better than the frozen reference on net result and risk?

Every answer carries its reason. Missing measurements give ``inconclusive``,
never a silent promotion.
"""
from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path

from bot_inventory import artifact_digest

REFERENCE_NAME = "reference.json"
NIGHTLY_NAME = "nightly_state.json"


def _file_hash(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()[:16]
    except OSError:
        return None


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def data_version(data_dir) -> dict:
    """Fingerprint of the data that a model was trained on."""
    root = Path(data_dir)
    models = root / "models"
    daily = _read_json(models / "crypto_daily.json")
    return {
        "bars_until": daily.get("data_until"),
        "markets_count": len(daily.get("markets") or ()),
        "report_hash": _file_hash(models / "crypto_daily.json"),
        "ledger_hash": _file_hash(models / "training_ledger.jsonl"),
        "reaction_labels_hash": _file_hash(models / "finbert-reaction-labels.jsonl"),
    }


def model_version(data_dir) -> dict:
    root = Path(data_dir)
    models = root / "models"
    return {
        "finbert": artifact_digest(models / "finbert-local"),
        "lightgbm": artifact_digest(models / "crypto_daily.json"),
        "lstm_ppo": artifact_digest(models / "experimental-both.json"),
        "orderbook": artifact_digest(models / "crypto_orderbook_1m.json"),
        "qwen": artifact_digest(models / "qwen-adaptation.json"),
        "benchmark": artifact_digest(models / "benchmark.json"),
    }


def config_version(root) -> dict:
    base = Path(root)
    return {
        "config.toml": _file_hash(base / "config.toml"),
        "config.local.toml": _file_hash(base / "config.local.toml"),
    }


def freeze_reference(data_dir, root=None, *, benchmark: dict | None = None) -> dict:
    """Freeze the current state as the comparison baseline; never overwrites it."""
    data_dir = Path(data_dir)
    target = data_dir / "models" / REFERENCE_NAME
    if target.exists():
        return {"frozen": False, "reason": "Referenz existiert bereits.", **_read_json(target)}
    payload = {
        "frozen_at": datetime.now(UTC).isoformat(),
        "data": data_version(data_dir),
        "model": model_version(data_dir),
        "config": config_version(root or Path.cwd()),
        "benchmark": benchmark if benchmark is not None else _read_json(
            data_dir / "models" / "benchmark.json"),
        "note": "Eingefrorene Vergleichsbasis. Ein Kandidat ersetzt sie nur nach Prüfung.",
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"frozen": True, **payload}


def compare_candidate(reference: dict, candidate: dict, *,
                      min_net_gain_eur: float = 1.0) -> dict:
    """Decide whether a candidate beats the frozen reference, with reasons.

    ``candidate`` and ``reference`` use ``net_eur``, ``max_drawdown_pct`` and
    ``trades``. Missing or non-finite metrics keep the answer inconclusive.
    """
    def metric(row, key):
        value = (row or {}).get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    reference = reference.get("benchmark") if isinstance(reference, dict) and "benchmark" in reference else reference
    ref_net = metric(reference, "net_eur")
    ref_dd = metric(reference, "max_drawdown_pct")
    cand_net = metric(candidate, "net_eur")
    cand_dd = metric(candidate, "max_drawdown_pct")
    trades = metric(candidate, "trades")
    if None in (ref_net, cand_net) or trades is None or trades < 1:
        return {"decision": "inconclusive",
                "reason": "Nettoergebnis oder Tradezahl fehlt; ohne Messung keine Aussage.",
                "auto_promote": False}
    if ref_dd is None or cand_dd is None:
        return {"decision": "inconclusive",
                "reason": "Drawdown fehlt; Risiko nicht vergleichbar.",
                "auto_promote": False}
    if cand_dd > ref_dd + 1e-9:
        return {"decision": "keep_reference",
                "reason": f"Kandidat hat höheren Drawdown ({cand_dd:.2f} % > {ref_dd:.2f} %).",
                "delta_net_eur": round(cand_net - ref_net, 6), "auto_promote": False}
    delta = cand_net - ref_net
    if delta >= min_net_gain_eur:
        return {"decision": "candidate_better",
                "reason": f"Netto +{delta:.2f} EUR bei nicht höherem Drawdown; Freigabe bleibt manuell.",
                "delta_net_eur": round(delta, 6), "auto_promote": False}
    return {"decision": "keep_reference",
            "reason": f"Nettozuwachs {delta:.2f} EUR unter der Schwelle {min_net_gain_eur:.2f} EUR.",
            "delta_net_eur": round(delta, 6), "auto_promote": False}


def nightly_due(data_dir, *, now: datetime | None = None, min_interval_hours: float = 24.0,
                drift_pct: float | None = None, drift_threshold_pct: float = 15.0) -> dict:
    """Bounded retraining only for new data, drift or an explicit first run."""
    now = now or datetime.now(UTC)
    data_dir = Path(data_dir)
    reference = _read_json(data_dir / "models" / REFERENCE_NAME)
    state = _read_json(data_dir / "models" / NIGHTLY_NAME)
    if not reference:
        return {"due": True, "reason": "Keine eingefrorene Referenz; erster begrenzter Lauf."}
    last = state.get("last_run_at")
    if isinstance(last, str):
        try:
            elapsed = (now - datetime.fromisoformat(last)).total_seconds() / 3600
        except ValueError:
            elapsed = 0.0
        if elapsed < min_interval_hours:
            return {"due": False, "reason": f"Letzter Lauf vor {elapsed:.1f} h; Mindestabstand "
                                            f"{min_interval_hours:.0f} h."}
    current = data_version(data_dir)
    if current != reference.get("data"):
        return {"due": True, "reason": "Neuer Datenstand gegenüber der eingefrorenen Referenz.",
                "data_version": current}
    if isinstance(drift_pct, (int, float)) and not isinstance(drift_pct, bool) \
            and float(drift_pct) >= drift_threshold_pct:
        return {"due": True, "reason": f"Messbare Drift {float(drift_pct):.1f} % >= "
                                        f"{drift_threshold_pct:.1f} %."}
    return {"due": False, "reason": "Datenstand unverändert und keine Drift gemessen."}


def record_nightly(data_dir, result: dict, *, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    payload = {"last_run_at": now.isoformat(), **result}
    target = Path(data_dir) / "models" / NIGHTLY_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload
