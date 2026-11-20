"""What each Spreadwerk bot is, and whether the training suite can train it.

The inventory is deliberately explicit: a bot that follows fixed rules is not
"training" just because a suite ran. Every entry names the module that executes
it, the kind of adaptation it supports and the artifact that proves a run.

Kinds:
``weights``            supervised/interactive model weights are fitted.
``prompt_adapter``     system prompt and few-shot examples, no weight update.
``parameter_search``   historical parameter search, no live order permission.
``online_calibration`` thresholds are fixed; only buffers adapt from new quotes.
``fixed_rules``        deterministic rules, no learning at all.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

BOTS: tuple[dict, ...] = (
    {
        "key": "lightgbm", "label": "LightGBM Richtungsmodell", "module": "strategy_lab.py",
        "kind": "weights", "trainable": True, "step": "lightgbm",
        "artifact": "models/crypto_daily.json",
        "reason": "Supervisiertes Walk-Forward-Training auf Tageskerzen.",
    },
    {
        "key": "lstm", "label": "PyTorch LSTM", "module": "model_experiments.py",
        "kind": "weights", "trainable": True, "step": "lstm",
        "artifact": "models/experimental-both.json",
        "reason": "Sequenzmodell mit innerer Hysterese-Kalibrierung.",
    },
    {
        "key": "ppo", "label": "FinRL / PPO Agent", "module": "model_experiments.py",
        "kind": "weights", "trainable": True, "step": "ppo",
        "artifact": "models/experimental-both.json",
        "reason": "Reinforcement Learning im 25-EUR-Papiersimulator.",
    },
    {
        "key": "finbert", "label": "FinBERT Stimmungsmodell", "module": "sentiment_worker.py",
        "kind": "weights", "trainable": True, "step": "finbert",
        "artifact": "models/finbert-local",
        "reason": "CPU-Fine-Tuning auf zeitgestempelten Kursreaktionen.",
    },
    {
        "key": "orderbook", "label": "Orderbuch-Mikrostruktur", "module": "orderbook_lab.py",
        "kind": "weights", "trainable": True, "step": "orderbook",
        "artifact": "models/crypto_orderbook_1m.json",
        "reason": "Minuten-Orderbuchprobe mit eigenen Freigabekriterien.",
    },
    {
        "key": "qwen", "label": "Qwen Lokal (Rolle)", "module": "qwen_trainer.py",
        "kind": "prompt_adapter", "trainable": True, "step": "qwen",
        "artifact": "models/qwen-adaptation.json",
        "reason": "Prompt-/Few-Shot-Adaption, kein Gewichts-Fine-Tuning.",
    },
    {
        "key": "paper_live", "label": "Papier-Tick-Koordinator", "module": "paper_live.py",
        "kind": "fixed_rules", "trainable": False, "step": None,
        "artifact": None,
        "reason": "Feste Regeln für Losgröße, Take-Profit und Stop; kein Lernverfahren.",
    },
    {
        "key": "paper_arbitrage", "label": "Papier-Arbitrage", "module": "arbitrage.py",
        "kind": "online_calibration", "trainable": False, "step": None,
        "artifact": "paper.db",
        "reason": "Gebühren- und Pufferschwellen sind fest; Puffer kalibriert nur online.",
    },
    {
        "key": "strategy_swarm", "label": "Strategie-Schwarm", "module": "swarm_lab.py",
        "kind": "parameter_search", "trainable": True, "step": None,
        "artifact": "swarm/ledger.db",
        "reason": "Parameter-Suche über historische Kerzen; eigener Lauf, nicht Teil der Suite.",
    },
    {
        "key": "bot_network", "label": "Berater-Netzwerk", "module": "bot_network.py",
        "kind": "fixed_rules", "trainable": False, "step": None,
        "artifact": "agent_network.jsonl",
        "reason": "Beratende Rollen ohne Orderrecht; keine Gewichte, kein Training.",
    },
    {
        "key": "allocator", "label": "Mikro-Kapital-Allokator", "module": "allocator.py",
        "kind": "fixed_rules", "trainable": False, "step": None,
        "artifact": None,
        "reason": "Deterministische Risiko- und Größenregeln, keine gelernten Parameter.",
    },
    {
        "key": "live_gate", "label": "5-Gate-Schutzschleuse", "module": "live_gate.py",
        "kind": "fixed_rules", "trainable": False, "step": None,
        "artifact": "live_gate.json",
        "reason": "Freigabeprüfung; darf nicht durch Training verändert werden.",
    },
)


def artifact_digest(path: Path) -> str | None:
    """Short content hash for a file, or a stable manifest hash for a model folder."""
    try:
        if path.is_file():
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            return digest.hexdigest()[:16]
        if path.is_dir():
            digest = hashlib.sha256()
            for item in sorted(path.rglob("*")):
                if item.is_file():
                    digest.update(str(item.relative_to(path)).encode("utf-8"))
                    digest.update(str(item.stat().st_size).encode("ascii"))
            return digest.hexdigest()[:16]
    except OSError:
        return None
    return None


def inventory(data_dir) -> dict:
    """Return every bot with its adaptation kind and current artifact proof."""
    root = Path(data_dir)
    rows = []
    for bot in BOTS:
        row = dict(bot)
        artifact = row.get("artifact")
        path = root / artifact if artifact else None
        row["artifact_path"] = str(path) if path else None
        row["artifact_exists"] = bool(path and path.exists())
        row["artifact_hash"] = artifact_digest(path) if path and path.exists() else None
        rows.append(row)
    counts = {
        "total": len(rows),
        "trainable": sum(1 for row in rows if row["trainable"]),
        "in_suite": sum(1 for row in rows if row["step"]),
        "fixed_rules": sum(1 for row in rows if row["kind"] == "fixed_rules"),
    }
    return {"bots": rows, "counts": counts}


def apply_training_status(state: dict, steps: dict[str, str]) -> list[dict]:
    """Copy step outcomes onto the bots that a suite step actually trains."""
    result = []
    for bot in state.get("bots") or ():
        row = dict(bot)
        step = row.get("step")
        if step:
            row["training_status"] = steps.get(step, "not_run")
        else:
            row["training_status"] = "not_in_suite"
        result.append(row)
    return result
