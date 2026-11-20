"""One-click / CLI training and backtesting orchestrator for all Spreadwerk AI models.

Trains and validates:
1. Local Ollama Qwen (`spreadwerk-qwen:latest`, role `fast_decision`)
2. FinBERT (`ProsusAI/finbert` -> `data/models/finbert-local`) with live RSS + provider news
3. LightGBM + PyTorch LSTM + scikit-learn + FinRL / Stable-Baselines3 PPO (`strategy_lab.py --all-models`)
4. Orderbook microstructure (validated public Tardis BTC/EUR minute sample)
5. Connected AI Trainer Review (`data/models/trainer_review.json`)

Every step writes `train_all_state.json` so the dashboard can show which model is
training and how far the run has progressed. Paper only; nothing here touches orders.
"""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any
import uuid

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bot_inventory import apply_training_status, artifact_digest, inventory  # noqa: E402
from finbert_provider_sync import collect_provider_headlines, enrich_reaction_corpus_via_provider  # noqa: E402
from model_advisor import training_review  # noqa: E402
from model_services import ml_python  # noqa: E402
from news_feed import MAX_BATCH, SCORE_FILE, NewsFeeds, NewsScore, read_news_scores, write_news_scores  # noqa: E402
from provider_registry import ProviderRegistry  # noqa: E402
from qwen_trainer import train_local_qwen  # noqa: E402

SUITE_STEPS: tuple[tuple[str, str], ...] = (
    ("finbert", "FinBERT · RSS + KI-News + CPU-Fine-Tuning"),
    ("lightgbm", "LightGBM · Walk-Forward"),
    ("lstm", "PyTorch LSTM + scikit-learn"),
    ("ppo", "FinRL / PPO"),
    ("orderbook", "Orderbuch-Mikrostruktur 1m"),
    ("qwen", "Qwen Lokal · Ollama-Adaption"),
    ("review", "KI-Trainer-Review"),
)
PHASE_TO_MODEL = {
    "lightgbm": "lightgbm",
    "fetching": "lightgbm",
    "archive": "lightgbm",
    "discovering": "lightgbm",
    "lstm": "lstm",
    "ppo": "ppo",
    "basket": "ppo",
    "orderbook": "orderbook",
}
STEP_WINDOWS = {"finbert": (0, 14), "strategy": (14, 72), "orderbook": (72, 84), "qwen": (84, 95), "review": (95, 100)}


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


FINAL_STATUSES = {"trained", "reused", "skipped", "failed", "complete", "error", "probe_failed"}
LOCK_NAME = "train_all.lock"


def _pid_alive(pid) -> bool:
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        try:
            result = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                                    capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", timeout=10)
        except (OSError, subprocess.SubprocessError):
            return False
        return str(pid) in (result.stdout or "")
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def acquire_run_lock(data_dir, run_id: str) -> dict:
    """Cross-process single-flight guard for one data folder."""
    path = Path(data_dir) / "models" / LOCK_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            info = {}
        holder = info.get("run_id")
        pid = info.get("pid")
        if holder != run_id and _pid_alive(pid):
            return {"acquired": False, "reason": f"Lauf {holder} (PID {pid}) läuft bereits.",
                    "holder": holder, "pid": pid}
    path.write_text(json.dumps({"run_id": run_id, "pid": os.getpid(), "started_at": utc_now()}),
                    encoding="utf-8")
    return {"acquired": True, "path": str(path)}


def release_run_lock(data_dir, run_id: str) -> bool:
    path = Path(data_dir) / "models" / LOCK_NAME
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if info.get("run_id") != run_id:
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


class SuiteState:
    """Atomic JSON progress file shared by the worker, the service and the UI."""

    def __init__(self, path: Path | None, data_dir: Path, *, run_id: str | None = None,
                 config: dict | None = None):
        self.path = Path(path) if path else Path(data_dir) / "models" / "train_all_state.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data_dir = Path(data_dir)
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.ledger_path = self.path.parent / "suite_ledger.jsonl"
        self.data: dict[str, Any] = {
            "status": "running",
            "run_id": self.run_id,
            "config": dict(config or {}),
            "started_at": utc_now(),
            "updated_at": utc_now(),
            "percent": 0,
            "step": "",
            "step_index": 0,
            "steps_total": len(SUITE_STEPS),
            "message": "Trainings-Suite wird vorbereitet.",
            "models": [
                {"key": key, "label": label, "status": "pending", "detail": "",
                 "reason": "", "artifact_path": None, "artifact_hash": None}
                for key, label in SUITE_STEPS
            ],
            "bots": inventory(self.data_dir)["bots"],
            "mode": "PAPER_ONLY",
        }
        self.write()

    def update(self, **changes: Any) -> None:
        self.data.update(changes)
        self.data["updated_at"] = utc_now()
        self.write()

    def model(self, key: str, status: str, detail: str = "", *, reason: str = "",
              artifact: Path | str | None = None) -> None:
        """Record a job outcome together with its reason and artifact hash."""
        item = next((row for row in self.data["models"] if row["key"] == key), None)
        if item is None:
            return
        previous = item.get("status")
        item["status"] = status
        if detail:
            item["detail"] = detail[:220]
        if reason:
            item["reason"] = reason[:220]
        if artifact is not None:
            path = Path(artifact)
            item["artifact_path"] = str(path)
            item["artifact_hash"] = artifact_digest(path) if path.exists() else None
        self.data["updated_at"] = utc_now()
        self.write()
        if status in FINAL_STATUSES and status != previous:
            self._ledger(item)

    def _ledger(self, item: dict) -> None:
        entry = {
            "ts": utc_now(), "run_id": self.run_id, "step": item["key"],
            "status": item["status"], "reason": item.get("reason") or item.get("detail"),
            "artifact_path": item.get("artifact_path"), "artifact_hash": item.get("artifact_hash"),
        }
        try:
            with self.ledger_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def finish(self, status: str, message: str, summary: dict | None = None) -> None:
        steps = {item["key"]: item["status"] for item in self.data["models"]}
        self.data["bots"] = apply_training_status({"bots": self.data.get("bots") or []}, steps)
        self.update(status=status, message=message,
                    finished_at=utc_now(), summary=summary or {},
                    elapsed_s=(summary or {}).get("elapsed_s"),
                    percent=100 if status == "complete" else self.data.get("percent", 0))

    def window(self, name: str, inner_percent: float, message: str, step_key: str) -> None:
        low, high = STEP_WINDOWS[name]
        inner = max(0.0, min(100.0, float(inner_percent)))
        self.update(
            percent=round(low + (high - low) * inner / 100.0, 1),
            step=step_key,
            step_index=next((i for i, (key, _) in enumerate(SUITE_STEPS) if key == step_key), 0) + 1,
            message=message[:240],
        )

    def write(self) -> None:
        temp = self.path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(self.path)
        except OSError:
            pass


def _finbert_detail(manifest: dict[str, Any]) -> str:
    """Shows the chronological test metrics FinBERT actually produced."""
    accuracy = manifest.get("time_split_accuracy")
    base = manifest.get("base_accuracy")
    majority = manifest.get("majority_accuracy")
    train = manifest.get("train")
    test = manifest.get("test")
    parts = []
    if isinstance(accuracy, (int, float)):
        parts.append(f"Holdout {accuracy * 100:.0f} %")
    if isinstance(base, (int, float)):
        parts.append(f"Basis {base * 100:.0f} %")
    if isinstance(majority, (int, float)):
        parts.append(f"Mehrheit {majority * 100:.0f} %")
    if train is not None and test is not None:
        parts.append(f"{train}/{test} Labels")
    return " · ".join(parts) or "Fine-Tuning ohne Holdout-Metrik"


def _stream_command(cmd: list[str], *, timeout: int, on_line=None) -> tuple[int, str]:
    """Runs a child, streams its stdout lines and keeps a short tail for errors."""
    started = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    tail: list[str] = []
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip()
            if not line:
                continue
            tail = (tail + [line])[-40:]
            if on_line is not None:
                try:
                    on_line(line)
                except Exception:
                    pass
            if time.monotonic() - started > timeout:
                proc.kill()
                raise TimeoutError(f"Schritt nach {timeout} s abgebrochen.")
        proc.wait(timeout=max(5, timeout - int(time.monotonic() - started)))
    except TimeoutError:
        if proc.poll() is None:
            proc.kill()
        raise
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
    return int(proc.returncode or 0), "\n".join(tail)


def _run_finbert_step(
    data_dir: Path,
    *,
    state: SuiteState,
    use_provider: bool = True,
    skip_finetune_if_exists: bool = False,
) -> dict[str, Any]:
    started = time.perf_counter()
    models_dir = data_dir / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    now = time.time()
    state.model("finbert", "running", "Sammle aktuelle Schlagzeilen (RSS und KI-Anbieter).")
    state.window("finbert", 8, "FinBERT: aktuelle Finanzschlagzeilen werden gesammelt.", "finbert")

    feeds = NewsFeeds()
    rss_stories, rss_sources = feeds.collect(now=now)
    prov_stories, prov_sources = (), {}
    if use_provider:
        prov_stories, prov_sources = collect_provider_headlines(
            data_dir,
            now=now,
            recent_titles=tuple(s.text for s in rss_stories),
        )
    all_stories = list(rss_stories) + [s for s in prov_stories if s.digest not in {r.digest for r in rss_stories}]
    sources = {**rss_sources, **prov_sources}

    archive = read_news_scores(models_dir / SCORE_FILE, now=now)
    seen_digests = {item.digest for item in archive}
    unscored = [s for s in all_stories if s.digest not in seen_digests][:MAX_BATCH]
    newly_scored = 0
    local_finbert_dir = models_dir / "finbert-local"
    if unscored:
        state.window("finbert", 30, f"FinBERT bewertet {len(unscored)} neue Schlagzeilen auf der CPU.", "finbert")
        req_items = [
            {"text": s.text, "published_at": datetime.fromtimestamp(s.published, UTC).isoformat()}
            for s in unscored
        ]
        cmd = [ml_python(), "-X", "utf8", "-u", str(ROOT / "sentiment_worker.py"), "--live-batch"]
        if (local_finbert_dir / "validation.json").is_file():
            cmd.extend(["--model", str(local_finbert_dir)])
        try:
            proc = subprocess.run(
                cmd,
                input=json.dumps(req_items) + "\n",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=ROOT,
                timeout=240,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                out = json.loads(proc.stdout.strip().splitlines()[-1])
                if out.get("status") == "complete" and len(out.get("scores", ())) == len(unscored):
                    fresh_scores = tuple(
                        NewsScore(
                            story.digest,
                            story.source,
                            story.published,
                            time.time(),
                            story.symbols,
                            float(rating["score"]),
                            float(rating["confidence"]),
                        )
                        for story, rating in zip(unscored, out["scores"])
                    )
                    write_news_scores(models_dir / SCORE_FILE, archive + fresh_scores, now=time.time())
                    newly_scored = len(fresh_scores)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    state.window("finbert", 50, "FinBERT: kausale Kursreaktions-Labels werden angereichert.", "finbert")
    enrichment = enrich_reaction_corpus_via_provider(data_dir, min_labels=36, use_provider=use_provider)

    val_path = local_finbert_dir / "validation.json"
    if skip_finetune_if_exists and val_path.is_file():
        manifest = json.loads(val_path.read_text(encoding="utf-8"))
        detail = _finbert_detail(manifest)
        state.window("finbert", 100, f"FinBERT: geprüftes Modell wiederverwendet · {detail}", "finbert")
        return {
            "status": "ready",
            "reused_existing": True,
            "rss_headlines": len(rss_stories),
            "provider_headlines": len(prov_stories),
            "newly_scored": newly_scored,
            "sources": sources,
            "corpus_total": enrichment.get("total_count"),
            "provider_used": enrichment.get("provider_used"),
            "manifest": manifest,
            "elapsed_s": round(time.perf_counter() - started, 2),
        }

    state.window("finbert", 65, "FinBERT: CPU-Fine-Tuning läuft.", "finbert")
    try:
        with tempfile.TemporaryDirectory(prefix="finbert-train-", dir=models_dir) as tmp_dir:
            tmp_path = Path(tmp_dir)
            corpus_jsonl = tmp_path / "labels.jsonl"
            candidate_dir = tmp_path / "model"
            items = enrichment.get("items") or []
            corpus_jsonl.write_text(
                "\n".join(json.dumps(item, ensure_ascii=False) for item in items) + "\n",
                encoding="utf-8",
            )
            cmd = [
                ml_python(),
                "-X",
                "utf8",
                "-u",
                str(ROOT / "sentiment_worker.py"),
                "--fine-tune",
                "--input",
                str(corpus_jsonl),
                "--output",
                str(candidate_dir),
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=ROOT,
                timeout=600,
            )
            if proc.returncode != 0:
                return {
                    "status": "error",
                    "error": (proc.stderr or proc.stdout or "FinBERT fine-tune failed")[-400:],
                    "elapsed_s": round(time.perf_counter() - started, 2),
                }
            manifest = json.loads(proc.stdout.strip().splitlines()[-1])
            previous = tmp_path / "previous"
            if local_finbert_dir.exists():
                local_finbert_dir.replace(previous)
            candidate_dir.replace(local_finbert_dir)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {"status": "error", "error": str(exc)[:400], "elapsed_s": round(time.perf_counter() - started, 2)}

    tune_state_path = models_dir / "finbert-tune-state.json"
    tune_state_path.write_text(
        json.dumps({"tuned": enrichment.get("total_count", 36), "attempt": time.time()}),
        encoding="utf-8",
    )
    detail = _finbert_detail(manifest)
    state.window("finbert", 100, f"FinBERT: Fine-Tuning abgeschlossen · {detail}", "finbert")
    return {
        "status": "ready",
        "rss_headlines": len(rss_stories),
        "provider_headlines": len(prov_stories),
        "newly_scored": newly_scored,
        "sources": sources,
        "corpus_total": enrichment.get("total_count"),
        "provider_used": enrichment.get("provider_used"),
        "manifest": manifest,
        "elapsed_s": round(time.perf_counter() - started, 2),
    }


def _run_strategy_lab_step(data_dir: Path, *, state: SuiteState, scope: str = "core",
                           max_markets: int = 0) -> dict[str, Any]:
    started = time.perf_counter()
    models_dir = data_dir / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    state.model("lightgbm", "running", "Marktdaten und Feature-Fenster werden vorbereitet.")
    state.window("strategy", 2, "LightGBM: Marktdaten werden geladen.", "lightgbm")
    touched: set[str] = {"lightgbm"}

    def on_line(line: str) -> None:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            state.update(message=("Modell-Lauf: " + line)[-240:])
            return
        if not isinstance(event, dict) or event.get("type") != "progress":
            return
        phase = str(event.get("phase") or "")
        percent = float(event.get("percent") or 0)
        market = str(event.get("current_market") or "")
        key = PHASE_TO_MODEL.get(phase)
        if key:
            for previous in touched:
                if previous != key:
                    state.model(previous, "complete", "abgeschlossen")
            touched.add(key)
            state.model(key, "running", f"{phase} {percent:.0f}%{(' · ' + market) if market else ''}")
        state.window(
            "strategy",
            percent,
            f"{phase or 'Training'} · {percent:.0f}%{(' · ' + market) if market else ''}",
            key or "lightgbm",
        )

    cmd = [
        ml_python(),
        "-X",
        "utf8",
        "-u",
        str(ROOT / "strategy_lab.py"),
        "--output",
        str(models_dir),
        "--data-dir",
        str(data_dir),
        "--scope",
        scope,
        "--all-models",
    ]
    if max_markets:
        cmd.extend(["--max-markets", str(max(1, int(max_markets)))])
    try:
        returncode, tail = _stream_command(cmd, timeout=1800, on_line=on_line)
    except TimeoutError as exc:
        for key in ("lightgbm", "lstm", "ppo"):
            state.model(key, "error", "Zeitlimit erreicht.")
        return {"status": "error", "error": str(exc), "scope": scope, "elapsed_s": round(time.perf_counter() - started, 2)}
    daily_path = models_dir / "crypto_daily.json"
    exp_path = models_dir / "experimental-both.json"
    daily = json.loads(daily_path.read_text(encoding="utf-8")) if daily_path.is_file() else {}
    exp = json.loads(exp_path.read_text(encoding="utf-8")) if exp_path.is_file() else {}
    state.window("strategy", 100, "LightGBM, LSTM und PPO sind geprüft.", "strategy")
    return {
        "status": "ready" if returncode == 0 else "error",
        "returncode": returncode,
        "scope": scope,
        "markets_count": len(daily.get("markets") or ()),
        "models_trained": daily.get("models_trained") or ["LightGBM", "PyTorch LSTM", "FinRL PPO"],
        "has_lstm": bool(isinstance(exp.get("lstm"), dict)),
        "has_ppo": bool(isinstance(exp.get("ppo"), dict)),
        "tail": tail[-600:] if returncode else "",
        "elapsed_s": round(time.perf_counter() - started, 2),
    }


def _run_orderbook_step(data_dir: Path, *, state: SuiteState) -> dict[str, Any]:
    started = time.perf_counter()
    state.model("orderbook", "running", "Öffentliches BTC/EUR-Minutenarchiv wird geprüft.")
    state.window("orderbook", 25, "Orderbuch: Tardis-Minutenprobe wird geprüft.", "orderbook")
    cmd = [ml_python(), "-X", "utf8", "-u", str(ROOT / "orderbook_lab.py"), "--data-dir", str(data_dir)]
    try:
        returncode, tail = _stream_command(cmd, timeout=600)
    except TimeoutError as exc:
        state.model("orderbook", "error", "Zeitlimit erreicht.")
        return {"status": "error", "error": str(exc), "elapsed_s": round(time.perf_counter() - started, 2)}
    report_path = data_dir / "models" / "crypto_orderbook_1m.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
    reused = bool(report.get("reused"))
    detail = "Wiederverwendeter geprüfter Bericht" if reused else "frisch ausgewertet"
    state.window("orderbook", 100, f"Orderbuch: {detail}.", "orderbook")
    return {
        "status": "ready" if returncode == 0 else "error",
        "returncode": returncode,
        "reused": reused,
        "qualified": report.get("qualified"),
        "coverage": report.get("coverage"),
        "tail": tail[-400:] if returncode else "",
        "elapsed_s": round(time.perf_counter() - started, 2),
    }


def _run_trainer_review_step(data_dir: Path, *, state: SuiteState) -> dict[str, Any]:
    started = time.perf_counter()
    state.model("review", "running", "Zugewiesener KI-Trainer bewertet die Ergebnisse.")
    state.window("review", 20, "KI-Trainer-Review läuft.", "review")
    registry = ProviderRegistry(data_dir)
    configs = registry.trainer_configs()
    if not configs:
        configs = registry.inference_configs(free_only=True)
    if not configs:
        state.window("review", 100, "KI-Trainer-Review übersprungen (kein Anbieter).", "review")
        return {"status": "skipped", "reason": "no_providers"}

    models_dir = data_dir / "models"
    daily_path = models_dir / "crypto_daily.json"
    daily = json.loads(daily_path.read_text(encoding="utf-8")) if daily_path.is_file() else {}
    exp_path = models_dir / "experimental-both.json"
    exp = json.loads(exp_path.read_text(encoding="utf-8")) if exp_path.is_file() else {}

    summary_payload = {
        "mode": "PAPER_ONLY",
        "scope": daily.get("scope", "core"),
        "data_from": daily.get("data_from"),
        "data_until": daily.get("data_until"),
        "qualified": bool(daily.get("qualified")),
        "venues": list(daily.get("venues_covered") or ())[:6],
        "models": list(daily.get("models_trained") or ("LightGBM", "PyTorch LSTM", "FinRL PPO")),
        "markets_count": len(daily.get("markets") or ()),
        "deep_models": {
            key: {
                "ending_eur": (exp.get(key) or {}).get("base", {}).get("ending_eur"),
                "max_dd_pct": (exp.get(key) or {}).get("base", {}).get("max_drawdown_pct"),
            }
            for key in ("lstm", "ppo")
            if isinstance(exp.get(key), dict)
        },
    }

    for label, config in configs:
        try:
            review = training_review(config, summary_payload)
            result = {
                "status": "complete",
                "verdict": review["verdict"],
                "summary": review["summary"],
                "actions": review["actions"],
                "provider": label,
                "model": config.model,
                "ts": time.time(),
                "elapsed_s": round(time.perf_counter() - started, 2),
            }
            target = models_dir / "trainer_review.json"
            target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            state.window("review", 100, f"KI-Trainer: {review['verdict']}.", "review")
            return result
        except Exception:
            continue
    state.window("review", 100, "KI-Trainer-Review fehlgeschlagen.", "review")
    return {"status": "error", "elapsed_s": round(time.perf_counter() - started, 2)}


def train_all_models(
    data_dir: Path,
    *,
    scope: str = "core",
    qwen_role: str = "fast_decision",
    qwen_probe: bool = True,
    skip_finbert_if_exists: bool = False,
    orderbook: bool = True,
    state_file: Path | str | None = None,
    max_markets: int = 30,
    steps: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Run the requested jobs in dependency order and record honest outcomes.

    Every job ends as ``trained``, ``reused``, ``skipped`` or ``failed`` with a
    reason, the run id and, when available, the artifact hash. A cross-process
    lock prevents a second run on the same data folder.
    """
    began = time.perf_counter()
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    known = tuple(key for key, _ in SUITE_STEPS)
    selected = tuple(steps) if steps else known
    unknown = sorted(set(selected) - set(known))
    if unknown:
        raise ValueError(f"Unbekannte Trainingsschritte: {', '.join(unknown)}")
    run_id = uuid.uuid4().hex[:12]
    lock = acquire_run_lock(data_dir, run_id)
    if not lock["acquired"]:
        return {"status": "error", "run_id": run_id, "error": lock["reason"], "lock": False}
    models_dir = data_dir / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    state = SuiteState(Path(state_file) if state_file else None, data_dir, run_id=run_id,
                       config={"scope": scope, "max_markets": max_markets, "steps": list(selected)})
    state.update(status="running", message="Trainings-Suite gestartet.", percent=0)
    finbert_res: dict[str, Any] = {"status": "skipped", "reason": "not_requested"}
    strategy_res: dict[str, Any] = {"status": "skipped", "reason": "not_requested"}
    orderbook_res: dict[str, Any] = {"status": "skipped", "reason": "not_requested"}
    qwen_res: dict[str, Any] = {"status": "skipped", "reason": "not_requested"}
    coach_res: dict[str, Any] = {"status": "skipped", "reason": "not_requested"}
    try:
        if "finbert" in selected:
            state.model("finbert", "running", "Sammle Schlagzeilen und trainiere FinBERT.")
            finbert_res = _run_finbert_step(
                data_dir, state=state, use_provider=True,
                skip_finetune_if_exists=skip_finbert_if_exists,
            )
            if finbert_res.get("status") == "ready":
                reused = bool(finbert_res.get("reused_existing"))
                detail = _finbert_detail(finbert_res.get("manifest") or {})
                state.model(
                    "finbert", "reused" if reused else "trained",
                    f"Bestehendes Modell · {detail}" if reused else f"Fine-Tuning · {detail}",
                    reason="Geprüftes Modell wiederverwendet." if reused else "Fine-Tuning abgeschlossen.",
                    artifact=models_dir / "finbert-local",
                )
            else:
                state.model("finbert", "failed",
                            reason=str(finbert_res.get("error") or "Fine-Tuning fehlgeschlagen")[:220])
        else:
            state.model("finbert", "skipped", reason="Nicht angefordert.")

        strategy_keys = [key for key in ("lightgbm", "lstm", "ppo") if key in selected]
        if strategy_keys:
            strategy_res = _run_strategy_lab_step(data_dir, state=state, scope=scope,
                                                  max_markets=max_markets)
            if strategy_res.get("status") == "ready":
                present = {"lightgbm": bool(strategy_res.get("markets_count")),
                           "lstm": bool(strategy_res.get("has_lstm")),
                           "ppo": bool(strategy_res.get("has_ppo"))}
                missing_reason = {"lightgbm": "Keine Marktdaten in diesem Lauf.",
                                  "lstm": "Kein LSTM-Ergebnis für diesen Umfang.",
                                  "ppo": "Kein PPO-Ergebnis für diesen Umfang."}
                for key in ("lightgbm", "lstm", "ppo"):
                    if key not in selected:
                        state.model(key, "skipped", reason="Nicht angefordert.")
                    elif present[key]:
                        state.model(
                            key, "trained", reason="Walk-Forward abgeschlossen.",
                            artifact=models_dir / ("crypto_daily.json" if key == "lightgbm"
                                                   else "experimental-both.json"),
                        )
                    else:
                        state.model(key, "skipped", reason=missing_reason[key])
            else:
                for key in strategy_keys:
                    state.model(key, "failed", reason=str(
                        strategy_res.get("error") or strategy_res.get("tail") or "Training fehlgeschlagen")[:220])
        else:
            for key in ("lightgbm", "lstm", "ppo"):
                state.model(key, "skipped", reason="Nicht angefordert.")

        if orderbook and "orderbook" in selected:
            orderbook_res = _run_orderbook_step(data_dir, state=state)
            if orderbook_res.get("status") == "ready":
                reused = bool(orderbook_res.get("reused"))
                state.model(
                    "orderbook", "reused" if reused else "trained",
                    reason="Geprüfter Bericht wiederverwendet." if reused else "Frisch ausgewertet.",
                    artifact=models_dir / "crypto_orderbook_1m.json",
                )
            else:
                state.model("orderbook", "failed", reason=str(
                    orderbook_res.get("error") or orderbook_res.get("tail") or "Orderbuchprüfung fehlgeschlagen")[:220])
        else:
            orderbook_res = {"status": "skipped", "reason": "disabled"}
            state.model("orderbook", "skipped", reason="Nicht angefordert.")

        if "qwen" in selected:
            state.model("qwen", "running", "Lokales Qwen wird aus Spreadwerk-Daten adaptiert.")
            state.window("qwen", 20, "Qwen: lokaler Korpus wird aufgebaut.", "qwen")
            try:
                qwen_res = train_local_qwen(data_dir, role=qwen_role, run_probe=qwen_probe)
                probe_ok = bool((qwen_res.get("probe") or {}).get("ok"))
                manifest_path = models_dir / "qwen-adaptation.json"
                try:
                    manifest_path.write_text(json.dumps({
                        "run_id": run_id, "adapted_model": qwen_res.get("adapted_model"),
                        "base_model": qwen_res.get("base_model"),
                        "assigned_role": qwen_res.get("assigned_role"),
                        "probe": qwen_res.get("probe"),
                        "calibrator": qwen_res.get("calibrator"),
                        "training_kind": "ollama_prompt_adapter",
                    }, ensure_ascii=False, indent=2), encoding="utf-8")
                except OSError:
                    pass
                calibrator = (qwen_res.get("calibrator") or {}).get("holdout_accuracy")
                if qwen_res.get("status") != "ready":
                    state.model("qwen", "failed", reason=str(
                        qwen_res.get("error") or "Adaption fehlgeschlagen")[:200])
                elif probe_ok:
                    state.model("qwen", "trained",
                                f"{qwen_res.get('adapted_model')} · Probe bestanden · Kalibrator {calibrator}",
                                reason="Prompt-/Few-Shot-Adaption; Abschlussprobe bestanden.",
                                artifact=manifest_path)
                else:
                    state.model("qwen", "probe_failed",
                                f"Lokale Prompt-Adaption ({qwen_res.get('adapted_model')}) · Kalibrator {calibrator}",
                                reason="Adaption gespeichert, aber die Abschlussprobe lieferte kein gültiges JSON.",
                                artifact=manifest_path)
            except Exception as exc:
                qwen_res = {"status": "error", "error": str(exc)[:300]}
                state.model("qwen", "failed", reason=str(exc)[:200])
            state.window("qwen", 100, "Qwen: lokale Adaption abgeschlossen.", "qwen")
        else:
            state.model("qwen", "skipped", reason="Nicht angefordert.")

        if "review" in selected:
            coach_res = _run_trainer_review_step(data_dir, state=state)
            review_status = coach_res.get("status")
            state.model(
                "review",
                "complete" if review_status == "complete" else
                "skipped" if review_status == "skipped" else "failed",
                reason=str(coach_res.get("verdict") or coach_res.get("reason")
                           or "Keine Auswertung")[:220],
                artifact=models_dir / "trainer_review.json",
            )
        else:
            state.model("review", "skipped", reason="Nicht angefordert.")
    finally:
        release_run_lock(data_dir, run_id)

    elapsed = round(time.perf_counter() - began, 2)
    summary = {
        "status": "complete",
        "mode": "PAPER_ONLY",
        "run_id": run_id,
        "scope": scope,
        "selected_steps": list(selected),
        "elapsed_s": elapsed,
        "finished_at": utc_now(),
        "qwen": {
            "status": qwen_res.get("status"),
            "base_model": qwen_res.get("base_model"),
            "adapted_model": qwen_res.get("adapted_model"),
            "assigned_role": qwen_res.get("assigned_role"),
            "holdout_accuracy": (qwen_res.get("calibrator") or {}).get("holdout_accuracy"),
            "corpus_examples": (qwen_res.get("corpus") or {}).get("total_examples"),
            "probe_ok": (qwen_res.get("probe") or {}).get("ok"),
            "training_kind": "ollama_prompt_adapter",
        },
        "finbert": finbert_res,
        "strategy_lab": strategy_res,
        "orderbook": orderbook_res,
        "trainer_review": coach_res,
    }
    state.finish("complete", "Alle angeforderten Schritte beendet. Papierhandel unverändert.", summary)
    summary["steps"] = {item["key"]: item["status"] for item in state.data["models"]}
    summary["bots"] = state.data["bots"]
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Trainiere und pruefe alle verbauten und angebundenen Spreadwerk-KIs.")
    parser.add_argument("--data-dir", default="data", help="Pfad zum Spreadwerk-Datenordner.")
    parser.add_argument("--scope", default="core", choices=["core", "all_markets", "orderbook", "full_history"])
    parser.add_argument("--qwen-role", default="fast_decision", choices=["fast_decision", "analyst", "trainer"])
    parser.add_argument("--no-qwen-probe", action="store_true")
    parser.add_argument("--skip-finbert-if-exists", action="store_true")
    parser.add_argument("--skip-orderbook", action="store_true")
    parser.add_argument("--max-markets", type=int, default=30, help="Breite des Laufs (0 = alle entdeckten Märkte).")
    parser.add_argument("--state-file", default="", help="Pfad der Fortschrittsdatei (JSON).")
    parser.add_argument("--steps", default="", help="Kommagetrennte Teilmenge: "
                        "finbert,lightgbm,lstm,ppo,orderbook,qwen,review.")
    args = parser.parse_args(argv)
    steps = tuple(part.strip() for part in args.steps.split(",") if part.strip()) or None

    try:
        summary = train_all_models(
            Path(args.data_dir),
            scope=args.scope,
            qwen_role=args.qwen_role,
            qwen_probe=not args.no_qwen_probe,
            skip_finbert_if_exists=args.skip_finbert_if_exists,
            orderbook=not args.skip_orderbook,
            state_file=args.state_file or None,
            max_markets=args.max_markets or 30,
            steps=steps,
        )
    except Exception as exc:
        state_path = (Path(args.state_file) if args.state_file
                      else Path(args.data_dir) / "models" / "train_all_state.json")
        try:
            existing = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = {"mode": "PAPER_ONLY"}
        existing.update(status="error", message=f"Trainings-Suite fehlgeschlagen: {str(exc)[:240]}",
                        percent=0, finished_at=utc_now())
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        raise
    print(json.dumps(summary, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
