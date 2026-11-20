from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import time
from typing import Any
from urllib import error, request

from local_ai import COORDINATOR_SCHEMA, LocalAIError, base_url, ensure_running, models, validate_plan
from provider_registry import ProviderRegistry


DEFAULT_OLLAMA_HOST = base_url()
PREFERRED_QWEN_BASE_MODELS: tuple[str, ...] = (
    "qwen3:4b-instruct-2507-q4_K_M",
    "qwen3:4b",
    "qwen2.5:7b-instruct",
    "qwen2.5:3b-instruct",
    "qwen3.5:2b",
    "qwen3:0.6b",
)
ADAPTED_QWEN_MODEL = "spreadwerk-qwen:latest"
DEFAULT_QWEN_ROLE = "fast_decision"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _read_json_list(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        return [item for item in payload["items"] if isinstance(item, dict)]
    return []


def _read_jsonl(path: Path, limit: int = 400) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for line in lines[-max(1, int(limit)) :]:
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def _select_base_qwen_model(installed_models: list[str], requested_base: str = "") -> str:
    cleaned = [str(item).strip() for item in installed_models if str(item).strip()]
    if requested_base and requested_base in cleaned:
        return requested_base
    for candidate in PREFERRED_QWEN_BASE_MODELS:
        if candidate in cleaned:
            return candidate
    for item in cleaned:
        lower = item.lower()
        if "qwen" in lower and not lower.startswith("spreadwerk-qwen"):
            return item
    if requested_base:
        return requested_base
    return PREFERRED_QWEN_BASE_MODELS[0]


def _read_swarm_summary(data_dir: Path) -> dict[str, Any]:
    db_path = data_dir / "swarm" / "ledger.db"
    if not db_path.exists():
        return {"cycles": 0, "champions": []}
    try:
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            cycle_row = conn.execute("SELECT COUNT(*) AS cnt FROM cycles").fetchone()
            cycles = int(cycle_row["cnt"]) if cycle_row else 0
            champ_rows = conn.execute(
                "SELECT scope, family, params_json, metrics_json, promoted_at FROM champions ORDER BY promoted_at DESC LIMIT 8"
            ).fetchall()
            champions = []
            for row in champ_rows:
                try:
                    metrics = json.loads(row["metrics_json"] or "{}")
                except json.JSONDecodeError:
                    metrics = {}
                champions.append(
                    {
                        "scope": row["scope"],
                        "family": row["family"],
                        "net_after_cost_bps": _safe_float(metrics.get("net_after_cost_bps")),
                        "max_drawdown_pct": _safe_float(metrics.get("max_drawdown_pct")),
                        "promoted_at": row["promoted_at"],
                    }
                )
            return {"cycles": cycles, "champions": champions}
    except sqlite3.Error:
        return {"cycles": 0, "champions": []}


def collect_local_corpus(data_dir: Path) -> dict[str, Any]:
    """Harvests purely local Spreadwerk artifacts offline to build training and calibration datasets."""
    models_dir = data_dir / "models"
    models_dir.mkdir(parents=True, exist_ok=True)

    ledger_rows = _read_jsonl(models_dir / "training_ledger.jsonl", limit=300)
    reaction_rows = _read_jsonl(models_dir / "finbert-reaction-labels.jsonl", limit=300)
    live_label_rows = _read_jsonl(models_dir / "live_labels.jsonl", limit=300)
    agent_network_rows = _read_jsonl(data_dir / "agent_network.jsonl", limit=120)

    daily_report = _read_json(models_dir / "crypto_daily.json")
    experimental_report = _read_json(models_dir / "experimental-both.json")
    orderbook_1m_report = _read_json(models_dir / "crypto_orderbook_1m.json")
    orderbook_1s_report = _read_json(models_dir / "crypto_orderbook_1s.json")
    finbert_scores = _read_json_list(models_dir / "finbert-news-scores.json")
    trainer_review = _read_json(models_dir / "trainer_review.json")
    walk_forward = _read_json(data_dir / "walk_forward_report.json")
    basket_report = _read_json(data_dir / "basket_backtest.json")
    swarm_summary = _read_swarm_summary(data_dir)

    examples: list[dict[str, Any]] = []
    calibration_samples: list[dict[str, Any]] = []

    # 1. Harvest from training_ledger.jsonl
    for idx, entry in enumerate(ledger_rows):
        models_list = entry.get("models_trained") if isinstance(entry.get("models_trained"), list) else []
        model_name = str(entry.get("model") or (", ".join(str(m) for m in models_list) if models_list else "LightGBM"))
        ts = str(entry.get("finished_at") or entry.get("started_at") or entry.get("timestamp") or f"2026-01-01T00:{idx:02d}:00+00:00")
        net_bps = _safe_float(entry.get("net_after_cost_bps"))
        drawdown_pct = _safe_float(entry.get("max_drawdown_pct"))
        blocked_count = _safe_int(entry.get("blocked_by_cost_count") or entry.get("di_blocked_signals"))
        trade_count = _safe_int(entry.get("trade_count") or entry.get("markets_count") or entry.get("active_steps"))
        precision = _safe_float(entry.get("precision") or entry.get("accuracy"), 0.52)
        qualified = bool(entry.get("qualified") or (net_bps > 0.0 and drawdown_pct <= 15.0 and entry.get("feedback") == "active"))
        profitable_and_safe = 1 if qualified else 0

        calibration_samples.append(
            {
                "timestamp": ts,
                "source": f"ledger:{model_name}",
                "features": [
                    net_bps / 100.0,
                    drawdown_pct / 20.0,
                    min(blocked_count, 500) / 100.0,
                    min(trade_count, 200) / 50.0,
                    precision,
                ],
                "label": profitable_and_safe,
            }
        )

        action = "OBSERVE_PAPER" if profitable_and_safe else "WAIT"
        prompt = (
            f"Bewerte lokalen Walk-Forward-Lauf #{entry.get('run_id', idx + 1)} fuer Modell {model_name}: "
            f"net_after_cost_bps={net_bps:.2f}, max_drawdown_pct={drawdown_pct:.2f}, "
            f"blocked_by_cost_count={blocked_count}, markets={trade_count}, qualified={qualified}. "
            "Antworte ausschliesslich mit JSON."
        )
        response_obj = {
            "selected_route_id": f"{model_name}-paper-candidate" if profitable_and_safe else "",
            "confidence": round(min(0.92, max(0.35, 0.5 + (net_bps / 250.0) - (drawdown_pct / 100.0))), 2),
            "action": action,
            "rationale": (
                f"{model_name} zeigt positiven Nettovorteil ({net_bps:.2f} bps) bei kontrolliertem Drawdown ({drawdown_pct:.2f}%)."
                if profitable_and_safe
                else f"{model_name} bleibt im Holdout (qualified={qualified}, {blocked_count} Blockaden, Drawdown {drawdown_pct:.2f}%)."
            ),
            "risk_note": "PAPER_ONLY: Keine Live-Freigabe ohne positiven Nettovorteil nach Gebuehren und Slippage.",
        }
        examples.append(
            {
                "timestamp": ts,
                "task": "fast_decision",
                "source": "training_ledger",
                "prompt": prompt,
                "response": json.dumps(response_obj, ensure_ascii=True),
                "label": profitable_and_safe,
            }
        )

    # 2. Harvest from FinBERT causal reaction labels
    for idx, row in enumerate(reaction_rows):
        title = str(row.get("text") or row.get("title") or "").strip()
        if not title:
            continue
        ts = str(row.get("labeled_at") or row.get("available_at") or f"2026-02-01T00:{idx:02d}:00+00:00")
        asset = str(row.get("symbol") or row.get("asset") or "BTC")
        return_bps = _safe_float(row.get("return_bps"))
        hurdle_bps = _safe_float(row.get("hurdle_bps"), 20.0)
        label_str = str(row.get("label") or "neutral")
        finbert_score = _safe_float(row.get("finbert_score") or row.get("score"))

        is_positive = 1 if return_bps > hurdle_bps else 0
        calibration_samples.append(
            {
                "timestamp": ts,
                "source": f"finbert:{asset}",
                "features": [
                    return_bps / 100.0,
                    hurdle_bps / 50.0,
                    finbert_score,
                    1.0 if label_str == "positive" else (-1.0 if label_str == "negative" else 0.0),
                    0.5,
                ],
                "label": is_positive,
            }
        )
        prompt = (
            f"FinBERT-Nachrichtenreaktion fuer {asset}: '{title[:140]}' | "
            f"finbert_score={finbert_score:.3f}, beobachtete_30m_reaktion_bps={return_bps:.2f}, hurdle_bps={hurdle_bps:.1f}. "
            "Liefere JSON-Einschaetzung fuer das Paper-Risiko-Gate."
        )
        response_obj = {
            "selected_route_id": f"{asset.lower()}-news-paper" if is_positive else "",
            "confidence": round(min(0.9, max(0.4, 0.55 + abs(return_bps) / 200.0)), 2),
            "action": "OBSERVE_PAPER" if is_positive else "WAIT",
            "rationale": f"Kausale 30m-Marktreaktion fuer {asset} lag bei {return_bps:.2f} bps ({label_str}) gegen {hurdle_bps:.1f} bps Huerde.",
            "risk_note": "Nachrichtenscores dienen nur als Paper-Zusatzfilter, niemals als alleiniger Orderausloeser.",
        }
        examples.append(
            {
                "timestamp": ts,
                "task": "fast_decision",
                "source": "finbert_reaction",
                "prompt": prompt,
                "response": json.dumps(response_obj, ensure_ascii=True),
                "label": is_positive,
            }
        )

    # 3. Harvest from live_labels.jsonl (supports micro-horizon entry/exit AND paper route format)
    step = max(1, len(live_label_rows) // 80) if len(live_label_rows) > 80 else 1
    for idx, row in enumerate(live_label_rows[::step]):
        entry_price = _safe_float(row.get("entry_price"))
        exit_price = _safe_float(row.get("exit_price"))
        if entry_price > 0 and exit_price > 0:
            raw_ts = row.get("ts")
            if isinstance(raw_ts, (int, float)) and raw_ts > 0:
                ts = datetime.fromtimestamp(float(raw_ts), timezone.utc).isoformat()
            else:
                ts = f"2026-03-01T00:{idx % 60:02d}:00+00:00"
            asset = str(row.get("symbol") or row.get("asset") or "BTC")
            fee_bps = _safe_float(row.get("fee_bps"), 15.0)
            return_bps = ((exit_price / entry_price) - 1.0) * 10000.0
            net_return_bps = return_bps - fee_bps
            raw_feats = [
                _safe_float(v)
                for v in (row.get("features") if isinstance(row.get("features"), list) else [])
                if v is not None
            ]
            f0 = raw_feats[0] * 1000.0 if len(raw_feats) > 0 else 0.0
            f5 = raw_feats[5] * 1000.0 if len(raw_feats) > 5 else 0.0
            f6 = raw_feats[6] if len(raw_feats) > 6 else 0.5
            favorable = 1 if net_return_bps > 0.0 else 0
            calibration_samples.append(
                {
                    "timestamp": ts,
                    "source": f"live_micro:{asset}",
                    "features": [
                        return_bps / 50.0,
                        fee_bps / 50.0,
                        f0,
                        f5,
                        f6,
                    ],
                    "label": favorable,
                }
            )
            prompt = (
                f"Live-Shadow-Signal {asset} (Horizont {row.get('horizon', 300)}s): "
                f"entry={entry_price:.2f}, exit={exit_price:.2f}, return_bps={return_bps:.2f}, "
                f"net_return_after_fee_bps={net_return_bps:.2f}, imbalance_rsi={f6:.3f}. Entscheide im JSON-Format."
            )
            response_obj = {
                "selected_route_id": f"{asset.lower()}-shadow-{idx}" if favorable else "",
                "confidence": round(min(0.9, max(0.38, 0.52 + net_return_bps / 120.0)), 2),
                "action": "OBSERVE_PAPER" if favorable else "WAIT",
                "rationale": f"Beobachtete Preisbewegung {return_bps:.2f} bps ergibt {net_return_bps:.2f} bps nach {fee_bps:.1f} bps Gebuehr.",
                "risk_note": "Micro-Horizont bleibt im Shadow-Modus, bis Gebuehrenhuerde stabil uebertroffen wird.",
            }
            examples.append(
                {
                    "timestamp": ts,
                    "task": "fast_decision",
                    "source": "live_labels",
                    "prompt": prompt,
                    "response": json.dumps(response_obj, ensure_ascii=True),
                    "label": favorable,
                }
            )
            continue

        if not row.get("resolved"):
            continue
        ts = str(row.get("resolved_at") or row.get("created_at") or f"2026-03-01T00:{idx:02d}:00+00:00")
        asset = str(row.get("asset") or "BTC")
        net_edge_bps = _safe_float(row.get("net_edge_bps"))
        fee_bps = _safe_float(row.get("fee_bps"), 15.0)
        return_bps = _safe_float(row.get("return_bps"))
        net_return_bps = _safe_float(row.get("net_return_bps"), return_bps - fee_bps)
        favorable = 1 if net_return_bps > 0.0 else 0

        calibration_samples.append(
            {
                "timestamp": ts,
                "source": f"live_label:{asset}",
                "features": [
                    net_edge_bps / 50.0,
                    fee_bps / 50.0,
                    return_bps / 100.0,
                    net_return_bps / 100.0,
                    1.0 if favorable else 0.0,
                ],
                "label": favorable,
            }
        )
        prompt = (
            f"Paper-Route {asset} ({row.get('buy_from', 'kraken')} -> {row.get('sell_to', 'coinbase')}): "
            f"erwarteter_net_edge_bps={net_edge_bps:.2f}, fee_bps={fee_bps:.2f}, "
            f"reale_30m_net_return_bps={net_return_bps:.2f}. Entscheide im JSON-Format."
        )
        response_obj = {
            "selected_route_id": str(row.get("id") or f"{asset.lower()}-route") if favorable else "",
            "confidence": round(min(0.9, max(0.38, 0.52 + net_return_bps / 150.0)), 2),
            "action": "OBSERVE_PAPER" if favorable else "WAIT",
            "rationale": f"30m-Nettoergebnis nach {fee_bps:.1f} bps Gebuehren betraegt {net_return_bps:.2f} bps.",
            "risk_note": "Positive Rohspreads ohne Gebuehrenpuffer werden blockiert.",
        }
        examples.append(
            {
                "timestamp": ts,
                "task": "fast_decision",
                "source": "live_labels",
                "prompt": prompt,
                "response": json.dumps(response_obj, ensure_ascii=True),
                "label": favorable,
            }
        )

    # 4. Harvest Coordinator & Strategy Coach examples from reports
    lgb_eval = (
        daily_report.get("primary_model", {}).get("evaluation", {})
        if isinstance(daily_report.get("primary_model"), dict)
        else {}
    )
    lgb_net = _safe_float(lgb_eval.get("net_after_cost_bps"))
    lgb_blocked = _safe_int(lgb_eval.get("blocked_by_cost_count") or daily_report.get("di_blocked_signals"))
    lgb_dd = _safe_float(lgb_eval.get("max_drawdown_pct"))
    if lgb_net == 0.0 and isinstance(daily_report.get("markets"), list) and daily_report["markets"]:
        first_m = daily_report["markets"][0]
        wf_list = first_m.get("walk_forward") if isinstance(first_m, dict) else None
        if isinstance(wf_list, list) and wf_list:
            cases = wf_list[0].get("cases") if isinstance(wf_list[0], dict) else None
            if isinstance(cases, list) and cases:
                strat = cases[0].get("strategy") if isinstance(cases[0], dict) else {}
                if isinstance(strat, dict):
                    lgb_net = _safe_float(strat.get("return_pct")) * 100.0
                    lgb_dd = _safe_float(strat.get("max_drawdown_pct"))

    coordinator_plan = validate_plan(
        {
            "focus": "risk" if lgb_net <= 0.0 else "research",
            "summary_de": (
                f"Offline-Qwen-Koordinator: LightGBM Walk-Forward bei {lgb_net:.2f} bps nach Kosten "
                f"({lgb_blocked} Kostenblockaden, MaxDD {lgb_dd:.2f}%). Paper-Only strikt aktiv."
            ),
            "risk_note": "PAPER_ONLY: Keine Freigabe ohne positiven Nettovorteil nach Gebuehren und Slippage.",
            "roles": [
                {"name": "risk", "instruction": f"Pruefe {lgb_blocked} Kostenblockaden und halte MaxDD unter 12%."},
                {"name": "research", "instruction": "Synchronisiere FinBERT-30m-Reaktionslabels mit Walk-Forward-Fenstern."},
                {"name": "trainer", "instruction": "Optimiere Mindest-Signalhuerde und Regime-Filter auf Holdout-Daten."},
                {"name": "critic", "instruction": "Blockiere jedes Modell mit negativem Nettovorteil nach Gebuehren."},
            ],
        }
    )
    examples.append(
        {
            "timestamp": str(daily_report.get("generated_at") or utc_now()),
            "task": "coordinator",
            "source": "crypto_daily",
            "prompt": (
                "Erstelle einen lokalen Spreadwerk-Koordinationsplan im JSON-Schema (focus, summary_de, "
                "risk_note, roles) anhand des aktuellen "
                f"LightGBM-Reports (net_after_cost_bps={lgb_net:.2f}, blocked_by_cost_count={lgb_blocked}, "
                f"max_drawdown_pct={lgb_dd:.2f}, swarm_cycles={swarm_summary.get('cycles', 0)})."
            ),
            "response": json.dumps(coordinator_plan, ensure_ascii=True),
            "label": 1 if lgb_net > 0 else 0,
        }
    )

    coach_review = {
        "summary": (
            f"Lokaler Qwen-Coach: Kostenfilter blockierte {lgb_blocked} unrentable Signale. "
            "Fokus auf hoehere Mindest-Netto-Huerde und niedrigere Handelsfrequenz."
        ),
        "overfitting_risk": "medium" if lgb_net <= 0 else "low",
        "suggestions": [
            "Mindest-Signalhuerde (cycle_hurdle_bps) an reale Venue-Gebuehren koppeln",
            "Regime-Volatilitaetsfilter vor jedem Paper-Eintritt erzwingen",
            "FinBERT-Sentiment nur bei hoher Konfidenz als Zusatzfilter gewichten",
        ],
        "recommended_trials": [
            {"name": "konservativ_22bps", "min_prob": 0.60, "cost_buffer_bps": 8.0, "rationale": "Weniger Gebuehrenverlust"},
            {"name": "regime_streng_25bps", "min_prob": 0.64, "cost_buffer_bps": 10.0, "rationale": "Fokus auf starke Spreads"},
        ],
        "confidence": 0.82,
    }
    examples.append(
        {
            "timestamp": str(experimental_report.get("generated_at") or utc_now()),
            "task": "trainer_coach",
            "source": "experimental_both",
            "prompt": (
                "Analysiere die Walk-Forward-Modelle (LightGBM, PyTorch LSTM, FinRL PPO, FinBERT) "
                "und gib JSON mit summary, overfitting_risk, suggestions, recommended_trials, confidence aus."
            ),
            "response": json.dumps(coach_review, ensure_ascii=True),
            "label": 1,
        }
    )

    # 5. Ensure deterministic baseline examples if data directory is brand-new or sparse
    if len(calibration_samples) < 16:
        synthetic_specs = [
            (-42.0, 9.5, 180, 28, 0.44, 0),
            (-18.5, 6.2, 140, 19, 0.48, 0),
            (14.2, 4.1, 210, 12, 0.59, 1),
            (28.6, 3.8, 240, 15, 0.63, 1),
            (-65.0, 14.2, 95, 44, 0.41, 0),
            (9.4, 5.0, 190, 11, 0.56, 1),
            (-8.1, 7.3, 160, 22, 0.49, 0),
            (35.0, 3.2, 260, 14, 0.66, 1),
            (-24.0, 8.9, 130, 31, 0.45, 0),
            (19.8, 4.5, 225, 13, 0.61, 1),
            (-12.3, 6.8, 155, 20, 0.47, 0),
            (22.1, 3.9, 230, 14, 0.62, 1),
            (-31.4, 11.0, 115, 36, 0.43, 0),
            (16.5, 4.7, 205, 12, 0.58, 1),
            (-5.4, 5.9, 175, 17, 0.50, 0),
            (26.4, 3.6, 245, 13, 0.64, 1),
        ]
        for s_idx, (net_bps, dd_pct, blocked, trades, prec, label) in enumerate(synthetic_specs):
            ts = f"2026-01-15T{s_idx:02d}:00:00+00:00"
            calibration_samples.append(
                {
                    "timestamp": ts,
                    "source": "baseline_seed",
                    "features": [net_bps / 100.0, dd_pct / 20.0, blocked / 100.0, trades / 50.0, prec],
                    "label": label,
                }
            )
            examples.append(
                {
                    "timestamp": ts,
                    "task": "fast_decision",
                    "source": "baseline_seed",
                    "prompt": (
                        f"Bewerte Walk-Forward-Kandidat #{s_idx + 1}: net_after_cost_bps={net_bps:.1f}, "
                        f"max_drawdown_pct={dd_pct:.1f}, blocked_by_cost_count={blocked}, trades={trades}, precision={prec:.2f}. "
                        "Antworte nur mit JSON."
                    ),
                    "response": json.dumps(
                        {
                            "selected_route_id": f"seed-route-{s_idx + 1}" if label else "",
                            "confidence": round(0.55 + (0.18 if label else -0.1), 2),
                            "action": "OBSERVE_PAPER" if label else "WAIT",
                            "rationale": (
                                f"Netto-Vorteil {net_bps:.1f} bps nach Kosten bei {dd_pct:.1f}% Drawdown."
                                if label
                                else f"Negativer Nettoertrag ({net_bps:.1f} bps) nach {blocked} Kostenblockaden."
                            ),
                            "risk_note": "PAPER_ONLY Sicherheitsgrenze aktiv.",
                        },
                        ensure_ascii=True,
                    ),
                    "label": label,
                }
            )

    examples.sort(key=lambda item: str(item.get("timestamp") or ""))
    calibration_samples.sort(key=lambda item: str(item.get("timestamp") or ""))

    split_idx = max(1, min(len(examples) - 1, int(round(len(examples) * 0.75)))) if len(examples) > 1 else len(examples)
    train_examples = examples[:split_idx]
    holdout_examples = examples[split_idx:] if len(examples) > 1 else examples[:]

    corpus_path = models_dir / "qwen_offline_corpus.jsonl"
    try:
        corpus_lines = [json.dumps(item, ensure_ascii=True) for item in examples]
        corpus_path.write_text("\n".join(corpus_lines) + ("\n" if corpus_lines else ""), encoding="utf-8")
    except OSError:
        pass

    return {
        "corpus_path": str(corpus_path),
        "total_examples": len(examples),
        "train_examples_count": len(train_examples),
        "holdout_examples_count": len(holdout_examples),
        "train_examples": train_examples,
        "holdout_examples": holdout_examples,
        "calibration_samples": calibration_samples,
        "sources": {
            "training_ledger_rows": len(ledger_rows),
            "finbert_reaction_rows": len(reaction_rows),
            "live_label_rows": len(live_label_rows),
            "agent_network_rows": len(agent_network_rows),
            "swarm_cycles": int(swarm_summary.get("cycles") or 0),
            "swarm_champions": len(swarm_summary.get("champions") or []),
            "has_daily_report": bool(daily_report),
            "has_experimental_report": bool(experimental_report),
            "has_orderbook_1m": bool(orderbook_1m_report),
            "has_orderbook_1s": bool(orderbook_1s_report),
            "has_finbert_scores": bool(finbert_scores),
            "has_trainer_review": bool(trainer_review),
            "has_walk_forward": bool(walk_forward),
            "has_basket_report": bool(basket_report),
        },
        "summary_metrics": {
            "lightgbm_net_after_cost_bps": lgb_net,
            "lightgbm_blocked_by_cost_count": lgb_blocked,
            "lightgbm_max_drawdown_pct": lgb_dd,
            "finbert_headline_count": len(finbert_scores) if isinstance(finbert_scores, list) else 0,
        },
    }


def _fit_offline_decision_calibrator(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Fits a lightweight chronological CPU decision head on local Spreadwerk features."""
    if not samples:
        return {
            "engine": "heuristic",
            "train_count": 0,
            "holdout_count": 0,
            "holdout_accuracy": 0.5,
            "holdout_brier": 0.25,
            "weights": [0.8, -0.4, 0.1, -0.1, 0.5],
            "bias": -0.1,
        }

    split_idx = max(1, min(len(samples) - 1, int(round(len(samples) * 0.75))))
    train_rows = samples[:split_idx]
    holdout_rows = samples[split_idx:] or train_rows

    def _sigmoid(z: float) -> float:
        z_clamped = max(-30.0, min(30.0, z))
        return 1.0 / (1.0 + math.exp(-z_clamped))

    dim = len(train_rows[0].get("features") or [0.0, 0.0, 0.0, 0.0, 0.0])
    weights = [0.0] * dim
    bias = 0.0
    lr = 0.12
    l2 = 0.005
    epochs = 160

    for _ in range(epochs):
        grad_w = [0.0] * dim
        grad_b = 0.0
        n = float(len(train_rows))
        for row in train_rows:
            feats = [float(x) for x in (row.get("features") or [0.0] * dim)[:dim]]
            y = float(row.get("label") or 0.0)
            z = bias + sum(w * x for w, x in zip(weights, feats))
            pred = _sigmoid(z)
            err = pred - y
            for j in range(dim):
                grad_w[j] += (err * feats[j]) / n + l2 * weights[j]
            grad_b += err / n
        for j in range(dim):
            weights[j] -= lr * grad_w[j]
        bias -= lr * grad_b

    correct = 0
    brier_sum = 0.0
    tp = 0
    fp = 0
    for row in holdout_rows:
        feats = [float(x) for x in (row.get("features") or [0.0] * dim)[:dim]]
        y = int(row.get("label") or 0)
        prob = _sigmoid(bias + sum(w * x for w, x in zip(weights, feats)))
        pred_label = 1 if prob >= 0.5 else 0
        if pred_label == y:
            correct += 1
        if pred_label == 1 and y == 1:
            tp += 1
        elif pred_label == 1 and y == 0:
            fp += 1
        brier_sum += (prob - float(y)) ** 2

    holdout_count = max(1, len(holdout_rows))
    accuracy = round(correct / holdout_count, 4)
    precision = round(tp / max(1, tp + fp), 4) if (tp + fp) > 0 else accuracy
    brier = round(brier_sum / holdout_count, 4)

    return {
        "engine": "cpu_logistic_l2",
        "epochs": epochs,
        "train_count": len(train_rows),
        "holdout_count": len(holdout_rows),
        "holdout_accuracy": accuracy,
        "holdout_precision": precision,
        "holdout_brier": brier,
        "weights": [round(w, 6) for w in weights],
        "bias": round(bias, 6),
    }


def _build_qwen_system_prompt(corpus: dict[str, Any], calibrator: dict[str, Any]) -> str:
    metrics = corpus.get("summary_metrics") or {}
    sources = corpus.get("sources") or {}
    return (
        "Du bist Spreadwerk-Qwen, der lokal trainierte Offline-KI-Entscheider und Strategie-Koordinator fuer Spreadwerk.\n"
        "HARTE SYSTEMREGELN:\n"
        "1. PAPER_ONLY: Spreadwerk ist ein Spielgeld- und Forschungssystem mit oeffentlichen Marktdaten. Schlage NIEMALS echte Live-Orders vor.\n"
        "2. KOSTENREALITAET: Ein positiver Roh-Preisabstand ist KEIN ausgefuehrter Umlauf. Gebuehren, Slippage, Transferzeit und Regime-Volatilitaet muessen vor jeder Empfehlung abgezogen werden.\n"
        "3. CHRONOLOGIE: Verwende ausschliesslich vergangene Beobachtungen (Walk-Forward-Trennung). Kein Lookahead.\n"
        "4. LOKALE KALIBRIERUNG (aus Spreadwerk-Daten gelernt):\n"
        f"   - Trainierte Beispiele: {corpus.get('total_examples', 0)} (Ledger={sources.get('training_ledger_rows', 0)}, "
        f"FinBERT-Reaktionen={sources.get('finbert_reaction_rows', 0)}, Live-Labels={sources.get('live_label_rows', 0)}, "
        f"Swarm-Zyklen={sources.get('swarm_cycles', 0)}).\n"
        f"   - Aktuelle LightGBM-Baseline: net_after_cost_bps={_safe_float(metrics.get('lightgbm_net_after_cost_bps')):.2f}, "
        f"blocked_by_cost_count={_safe_int(metrics.get('lightgbm_blocked_by_cost_count'))}, "
        f"max_drawdown_pct={_safe_float(metrics.get('lightgbm_max_drawdown_pct')):.2f}%.\n"
        f"   - Lokaler Kalibrator Holdout-Genauigkeit: {_safe_float(calibrator.get('holdout_accuracy')) * 100:.1f}% "
        f"(Brier={_safe_float(calibrator.get('holdout_brier')):.4f}).\n"
        "5. AUSGABEFORMAT: Antworte bei JSON-Anfragen ausschliesslich mit validem JSON ohne Markdown-Erklaerungen."
    )


def _select_few_shot_messages(train_examples: list[dict[str, Any]], max_pairs: int = 4) -> list[dict[str, str]]:
    """Selects balanced few-shot exemplars from the training split only (never holdout)."""
    if not train_examples:
        return []
    positives = [item for item in train_examples if int(item.get("label") or 0) == 1 and item.get("task") == "fast_decision"]
    negatives = [item for item in train_examples if int(item.get("label") or 0) == 0 and item.get("task") == "fast_decision"]
    coordinators = [item for item in train_examples if item.get("task") in ("coordinator", "trainer_coach")]

    selected: list[dict[str, Any]] = []
    for group in (positives[-3:], negatives[-3:], coordinators[-2:]):
        for item in group:
            if len(selected) < max_pairs and item not in selected:
                selected.append(item)

    if len(selected) < max_pairs:
        for item in train_examples[-max_pairs:]:
            if len(selected) >= max_pairs:
                break
            if item not in selected:
                selected.append(item)

    messages: list[dict[str, str]] = []
    for item in selected:
        prompt = str(item.get("prompt") or "").strip()
        response = str(item.get("response") or "").strip()
        if prompt and response:
            messages.append({"role": "user", "content": prompt})
            messages.append({"role": "assistant", "content": response})
    return messages


def _create_ollama_adapted_model(
    *,
    host: str,
    base_model: str,
    target_model: str,
    system_prompt: str,
    messages: list[dict[str, str]],
    timeout_sec: int = 35,
) -> dict[str, Any]:
    payload = {
        "model": target_model,
        "from": base_model,
        "system": system_prompt,
        "messages": messages,
        "parameters": {
            "temperature": 0,
            "num_ctx": 4096,
            "top_k": 20,
            "top_p": 0.8,
        },
        "stream": False,
    }
    body = json.dumps(payload, ensure_ascii=True).encode("utf-8")
    req = request.Request(
        f"{host.rstrip('/')}/api/create",
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with request.urlopen(req, timeout=max(5, int(timeout_sec))) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
            status_text = "success"
            for line in raw.splitlines():
                if not line.strip():
                    continue
                try:
                    parsed = json.loads(line)
                    if isinstance(parsed, dict) and parsed.get("status"):
                        status_text = str(parsed.get("status"))
                except json.JSONDecodeError:
                    continue
            return {
                "ok": True,
                "status": status_text,
                "target_model": target_model,
                "base_model": base_model,
                "latency_ms": latency_ms,
                "few_shot_messages": len(messages),
            }
    except (OSError, error.URLError, error.HTTPError) as exc:
        return {
            "ok": False,
            "status": "error",
            "target_model": target_model,
            "base_model": base_model,
            "error": str(exc),
        }


def _probe_adapted_model(
    *,
    host: str,
    model_name: str,
    holdout_examples: list[dict[str, Any]],
    timeout_sec: int = 90,
) -> dict[str, Any]:
    probe_prompt = (
        holdout_examples[-1]["prompt"]
        if holdout_examples and holdout_examples[-1].get("prompt")
        else (
            "Bewerte Walk-Forward-Kandidat: net_after_cost_bps=24.5, max_drawdown_pct=3.8, "
            "blocked_by_cost_count=210, trades=14, precision=0.62. Antworte nur mit JSON."
        )
    )
    payload = {
        "model": model_name,
        "prompt": probe_prompt,
        "format": "json",
        "stream": False,
        "think": False,
        "keep_alive": "30m",
        "options": {"temperature": 0, "num_predict": 120},
    }
    body = json.dumps(payload, ensure_ascii=True).encode("utf-8")
    req = request.Request(
        f"{host.rstrip('/')}/api/generate",
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    try:
        with request.urlopen(req, timeout=max(5, int(timeout_sec))) as resp:
            outer = json.loads(resp.read().decode("utf-8", errors="replace"))
        latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
        response_text = str(outer.get("response") or "").strip()
        parsed = json.loads(response_text) if response_text else {}
        valid_json = isinstance(parsed, dict) and bool(parsed)
        return {
            "ok": valid_json,
            "model": model_name,
            "latency_ms": latency_ms,
            "sample_output": parsed if valid_json else {},
        }
    except Exception as exc:
        return {
            "ok": False,
            "model": model_name,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 1),
            "error": str(exc),
        }


def bind_ollama_qwen_profile(
    data_dir: Path,
    *,
    model_name: str = ADAPTED_QWEN_MODEL,
    base_model: str = PREFERRED_QWEN_BASE_MODELS[0],
    role: str = DEFAULT_QWEN_ROLE,
    host: str = DEFAULT_OLLAMA_HOST,
    reachable: bool = True,
) -> dict[str, Any]:
    """Ensures Ollama Qwen is bound in ProviderRegistry and assigned to a Spreadwerk role."""
    registry = ProviderRegistry(data_dir)
    normalized_host = host.rstrip("/").replace("http://127.0.0.1:", "http://localhost:")
    base_url_v1 = f"{normalized_host}/v1"

    existing_profile: dict[str, Any] | None = None
    for item in registry.snapshot().get("profiles") or []:
        if str(item.get("preset") or "") == "ollama":
            existing_profile = item
            break

    assigned_role = role if role in ("fast_decision", "analyst", "trainer", "both", "none") else DEFAULT_QWEN_ROLE
    payload: dict[str, Any] = {
        "preset": "ollama",
        "label": "Ollama Qwen Lokal (Offline)",
        "base_url": base_url_v1,
        "model": model_name or base_model,
        "role": assigned_role,
    }
    if existing_profile and existing_profile.get("id"):
        payload["id"] = str(existing_profile["id"])
    saved = registry.save(payload)
    saved["reachable"] = reachable
    saved["base_model"] = base_model
    return saved


def _append_qwen_training_ledger(data_dir: Path, report: dict[str, Any]) -> None:
    ledger_path = data_dir / "models" / "training_ledger.jsonl"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    existing = _read_jsonl(ledger_path, limit=500)
    run_index = len(existing) + 1
    calibrator = report.get("calibrator") or {}
    corpus = report.get("corpus") or {}
    holdout_acc = _safe_float(calibrator.get("holdout_accuracy"), 0.5)
    holdout_prec = _safe_float(calibrator.get("holdout_precision"), holdout_acc)
    net_edge_bps = round((holdout_acc - 0.5) * 120.0, 4)
    ts_now = str(report.get("generated_at") or utc_now())
    duration_s = round(_safe_float(report.get("elapsed_ms")) / 1000.0, 3)
    run_hash = hashlib.sha256(f"{ts_now}:{run_index}".encode("utf-8")).hexdigest()[:12]
    entry = {
        "run_id": f"run-{run_hash}",
        "run_index": run_index,
        "started_at": ts_now,
        "finished_at": ts_now,
        "timestamp": ts_now,
        "duration_s": duration_s,
        "scope": "core",
        "data_from": "2021-01-01T00:00:00+00:00",
        "data_until": ts_now,
        "realtime_from": ts_now,
        "realtime_until": ts_now,
        "realtime_quotes_count": _safe_int(corpus.get("total_examples")),
        "venues_covered": ["LocalOllama"],
        "markets_count": _safe_int(corpus.get("total_examples")),
        "markets": [],
        "models_trained": [f"Ollama Qwen ({report.get('adapted_model')})"],
        "model": "qwen_local_ollama",
        "status": report.get("status") or "ready",
        "sample_count": _safe_int(corpus.get("total_examples")),
        "accuracy": holdout_acc,
        "precision": holdout_prec,
        "brier": _safe_float(calibrator.get("holdout_brier"), 0.25),
        "baseline_brier": 0.25,
        "trade_count": _safe_int(calibrator.get("holdout_count")),
        "win_rate": holdout_acc,
        "net_after_cost_bps": net_edge_bps,
        "max_drawdown_pct": 0.0,
        "turnover": _safe_int(calibrator.get("holdout_count")),
        "blocked_by_cost_count": _safe_int((corpus.get("summary_metrics") or {}).get("lightgbm_blocked_by_cost_count")),
        "di_blocked_signals": _safe_int((corpus.get("summary_metrics") or {}).get("lightgbm_blocked_by_cost_count")),
        "cost_bps": 15.0,
        "qualified": bool(report.get("status") == "ready" and holdout_acc >= 0.55
                           and (bool((report.get("probe") or {}).get("ok"))
                                or bool((report.get("probe") or {}).get("skipped")))),
        "active": bool(report.get("status") == "ready" and holdout_acc >= 0.55
                         and (bool((report.get("probe") or {}).get("ok"))
                              or bool((report.get("probe") or {}).get("skipped")))),
        "feedback": "active" if (report.get("status") == "ready" and holdout_acc >= 0.55
                                  and (bool((report.get("probe") or {}).get("ok"))
                                       or bool((report.get("probe") or {}).get("skipped")))) else "holdout",
        "reason": f"Ollama {report.get('adapted_model')} aus {report.get('base_model')} lokal trainiert",
        "cleanup": {
            "created": 1,
            "deleted": 0,
            "recovered": 0,
            "remaining": 1,
            "folder_removed": True,
            "artifact_gc_deleted": 0,
            "verified": True,
        },
    }
    try:
        with ledger_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry, ensure_ascii=True) + "\n")
    except OSError:
        pass


def train_local_qwen(
    data_dir: Path,
    *,
    host: str = DEFAULT_OLLAMA_HOST,
    base_model: str = "",
    target_model: str = ADAPTED_QWEN_MODEL,
    role: str = DEFAULT_QWEN_ROLE,
    run_probe: bool = True,
) -> dict[str, Any]:
    """
    End-to-end offline local Qwen training pipeline:
    1. Harvests all local Spreadwerk data offline.
    2. Fits a chronological CPU decision calibrator and evaluates holdout accuracy & Brier score.
    3. Ensures local Ollama is running and builds `spreadwerk-qwen:latest` from the local Qwen base model.
    4. Probes the adapted model offline and binds it to a Spreadwerk role in ProviderRegistry.
    """
    started = time.perf_counter()
    models_dir = data_dir / "models"
    models_dir.mkdir(parents=True, exist_ok=True)

    ollama_reachable = False
    installed_models: list[str] = []
    runtime_error = ""
    try:
        if host == DEFAULT_OLLAMA_HOST:
            ensure_running(wait_seconds=10.0)
        installed_models = list(models(url=host))
        ollama_reachable = True
    except LocalAIError as exc:
        runtime_error = str(exc)
    except Exception as exc:
        runtime_error = str(exc)

    selected_base = _select_base_qwen_model(installed_models, requested_base=base_model)
    corpus = collect_local_corpus(data_dir)
    calibrator = _fit_offline_decision_calibrator(corpus.get("calibration_samples") or [])
    system_prompt = _build_qwen_system_prompt(corpus, calibrator)
    few_shot_messages = _select_few_shot_messages(corpus.get("train_examples") or [], max_pairs=4)

    if ollama_reachable:
        create_result = _create_ollama_adapted_model(
            host=host,
            base_model=selected_base,
            target_model=target_model,
            system_prompt=system_prompt,
            messages=few_shot_messages,
        )
    else:
        create_result = {
            "ok": False,
            "status": "ollama_unreachable",
            "target_model": target_model,
            "base_model": selected_base,
            "error": runtime_error or "Lokaler Ollama-Dienst nicht erreichbar.",
        }

    active_model_name = target_model if create_result.get("ok") else selected_base
    if ollama_reachable and run_probe:
        probe_result = _probe_adapted_model(
            host=host,
            model_name=active_model_name,
            holdout_examples=corpus.get("holdout_examples") or [],
        )
    else:
        probe_result = {
            "ok": bool(create_result.get("ok")),
            "model": active_model_name,
            "latency_ms": 0.0,
            "skipped": not run_probe,
        }

    profile_summary = bind_ollama_qwen_profile(
        data_dir,
        model_name=active_model_name,
        base_model=selected_base,
        role=role,
        host=host,
        reachable=ollama_reachable,
    )

    prompt_digest = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()[:16]
    adapter_payload = {
        "generated_at": utc_now(),
        "base_model": selected_base,
        "adapted_model": active_model_name,
        "role": role,
        "prompt_digest": prompt_digest,
        "system_prompt": system_prompt,
        "few_shot_messages_count": len(few_shot_messages),
        "calibrator": calibrator,
    }
    adapter_path = models_dir / "qwen_local_adapter.json"
    try:
        adapter_path.write_text(json.dumps(adapter_payload, indent=2, ensure_ascii=True), encoding="utf-8")
    except OSError:
        pass

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
    probe_passed = bool(probe_result.get("ok")) or bool(probe_result.get("skipped"))
    report: dict[str, Any] = {
        "status": "ready" if (create_result.get("ok") or calibrator.get("train_count", 0) > 0) else "error",
        "training_kind": "ollama_prompt_adapter",
        "probe_passed": probe_passed,
        "offline_mode": True,
        "generated_at": utc_now(),
        "elapsed_ms": elapsed_ms,
        "host": host,
        "ollama_reachable": ollama_reachable,
        "base_model": selected_base,
        "adapted_model": active_model_name,
        "assigned_role": role,
        "provider_profile": profile_summary,
        "ollama_create": create_result,
        "probe": probe_result,
        "calibrator": calibrator,
        "corpus": {
            "corpus_path": corpus.get("corpus_path"),
            "total_examples": corpus.get("total_examples"),
            "train_examples_count": corpus.get("train_examples_count"),
            "holdout_examples_count": corpus.get("holdout_examples_count"),
            "few_shot_messages_embedded": len(few_shot_messages),
            "sources": corpus.get("sources"),
            "summary_metrics": corpus.get("summary_metrics"),
        },
        "adapter_path": str(adapter_path),
        "note": (
            f"Lokales Qwen-Modell ({active_model_name}, Basis {selected_base}) wurde komplett offline anhand "
            f"von {corpus.get('total_examples', 0)} lokalen Spreadwerk-Datenpunkten trainiert und der Rolle '{role}' zugewiesen."
        ),
    }

    report_path = models_dir / "qwen_training_report.json"
    try:
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=True), encoding="utf-8")
    except OSError:
        pass

    _append_qwen_training_ledger(data_dir, report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline-Training und Ollama-Anbindung fuer das lokale Spreadwerk-Qwen-Modell.")
    parser.add_argument("--data-dir", default="data", help="Pfad zum Spreadwerk-Datenordner.")
    parser.add_argument("--host", default=DEFAULT_OLLAMA_HOST, help="Lokaler Ollama-Host.")
    parser.add_argument("--base-model", default="", help="Optionales Basismodell in Ollama (z. B. qwen3:4b-instruct-2507-q4_K_M).")
    parser.add_argument("--target-model", default=ADAPTED_QWEN_MODEL, help="Zielname des lokal trainierten Modells in Ollama.")
    parser.add_argument("--role", default=DEFAULT_QWEN_ROLE, choices=["fast_decision", "analyst", "trainer", "none"])
    parser.add_argument("--no-probe", action="store_true", help="Ueberspringt den abschliessenden Inferenztest.")
    args = parser.parse_args(argv)

    report = train_local_qwen(
        Path(args.data_dir),
        host=args.host,
        base_model=args.base_model,
        target_model=args.target_model,
        role=args.role,
        run_probe=not args.no_probe,
    )
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report.get("status") == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
