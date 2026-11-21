"""Persistent one-click autopilot orchestrating research, training and reports.

The worker executes at most one archive/training job at a time. Long handler
loops heartbeat the queue and honour pause/cancel at safe boundaries. An
already running research job owned by the dashboard is never restarted or
cancelled unless the autopilot started it itself.
"""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic, sleep, time
from uuid import uuid4

from bot_network import Council
from champions import ChampionStore
from jobs import (CANCELLED, COMPLETED, FAILED, PAUSED, QUEUED, RUNNING,
                  JobQueue)
from lifecycle import Lifecycle
from research import _sample_days
from router import RouterError, TaskRouter
from swarm_lab import SwarmLab
from universe import Universe

CYCLE_JOBS = (
    ("data", "data_check", None, ()),
    ("research", "research", "archive-staging", ("data",)),
    ("train", "train", "archive-staging", ("research",)),
    ("validate", "validate", None, ("train",)),
    ("paper", "paper_evaluate", None, ("validate",)),
    ("ai", "ai_review", None, ("paper",)),
    ("report", "report", None, ("paper", "ai")),
    ("cleanup", "cleanup", "archive-staging", ("report",)),
)
ARCHIVE_TRAINING_JOBS = (
    ("data", "data_check", None, ()),
    ("train", "train", "archive-staging", ("data",)),
    ("validate", "validate", None, ("train",)),
    ("paper", "paper_evaluate", None, ("validate",)),
    ("report", "report", None, ("paper",)),
    ("cleanup", "cleanup", "archive-staging", ("report",)),
)
# One-click full pipeline: training starts immediately on every public EUR
# market with full history and live quotes. The deep all-archive pass is the
# last step and runs in the background after the cycle, never ahead of training.
EVERYTHING_JOBS = (
    ("data", "data_check", None, ()),
    ("warmup", "train_core", "archive-staging", ("data",)),
    ("train", "train", "archive-staging", ("warmup",)),
    ("validate", "validate", None, ("train",)),
    ("gates", "research_gates", None, ("validate",)),
    ("swarm", "swarm", "archive-staging", ("gates",)),
    ("paper", "paper_evaluate", None, ("swarm",)),
    ("ai", "ai_review", None, ("paper",)),
    ("activate", "activate", None, ("ai",)),
    ("cleanup", "cleanup", "archive-staging", ("activate",)),
    ("archive", "archive_tail", None, ("cleanup",)),
    ("report", "report", None, ("ai", "archive")),
)
SCOPES = ("core", "all_markets", "orderbook", "full_history", "everything")
SWARM_BUDGET_EVERYTHING = 300_000
RESEARCH_FRESH_HOURS = 18
TRAIN_TIMEOUT = 3 * 3600
RESEARCH_TIMEOUT = 3 * 3600
EVERYTHING_TIMEOUT = 72 * 3600
DAY_SECONDS = 86_400
FULL_RETRY_SECONDS = 6 * 3600


_JOB_SNAPSHOT_FIELDS = (
    "id",
    "cycle_id",
    "kind",
    "state",
    "progress",
    "message",
    "error",
    "created_at",
    "started_at",
    "finished_at",
)
_NON_ACTIVE_CYCLE_STATES = ("READY", "FAILED", "IDLE", "STOPPED", "CANCELLED")


class JobCancelled(RuntimeError):
    pass


def _read_json(path: Path):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError):
        return None


def _report_fresh(path: Path, hours=RESEARCH_FRESH_HOURS):
    report = _read_json(path)
    if not report:
        return False, "Kein Research-Bericht."
    try:
        stamp = datetime.fromisoformat(str(report.get("timestamp")))
        if stamp.tzinfo is None:
            return False, "Bericht ohne Zeitzone."
        age = (datetime.now(timezone.utc) - stamp).total_seconds() / 3600
    except (ValueError, TypeError):
        return False, "Berichtszeitstempel unlesbar."
    if not (report.get("cleanup") or {}).get("verified"):
        return False, "Letzte Bereinigung nicht verifiziert."
    if age > hours:
        return False, f"Bericht ist {age:.1f} h alt."
    return True, f"Bericht ist {age:.1f} h alt."


class Autopilot:
    def __init__(self, app, *, queue=None, lifecycle=None, router=None, champions=None):
        self.app = app
        self.data_dir = Path(app.data_dir)
        self.output = self.data_dir / "autopilot"
        self.output.mkdir(parents=True, exist_ok=True)
        self.queue = queue or JobQueue(self.output / "jobs.db", recover=True)
        self.lifecycle = lifecycle or Lifecycle(self.data_dir)
        self.router = router or TaskRouter(self.data_dir, app.providers)
        self.council = Council(self.router, self.data_dir / "agent_network.jsonl")
        self.champions = champions or ChampionStore(self.data_dir / "models")
        self.universe = Universe(self.data_dir)
        self.swarm = SwarmLab(self.data_dir)
        self.stop_event = Event()
        self.thread = None
        self.lock = Lock()
        self.enable_lock = Lock()
        self._last_snapshot = 0.0
        self._cache = None
        self._cooldown_until = 0.0
        self.owned_research_job = None
        self.archive_tail_cancel = None

    # --------------------------------------------------------------- control
    @property
    def enabled(self):
        return bool(self.queue.get_meta("enabled", False))

    def start_worker(self):
        with self.lock:
            if self.thread is not None and self.thread.is_alive():
                return
            self.stop_event.clear()
            self.thread = Thread(target=self._worker, name="autopilot", daemon=True)
            self.thread.start()

    def stop_worker(self):
        self.stop_event.set()
        thread = self.thread
        if thread is not None:
            thread.join(timeout=8)

    def enable(self, *, scope="core", all_models=False, continuous=True,
               wait_for_quotes=True):
        if scope not in SCOPES:
            raise ValueError("Unbekannter Trainingsumfang.")
        with self.enable_lock:
            cycle = self.queue.latest_cycle()
            cycle_state = self.queue.cycle_state(cycle["id"]) if cycle else "IDLE"
            active = bool(
                cycle
                and cycle.get("state") not in _NON_ACTIVE_CYCLE_STATES
                and cycle_state not in _NON_ACTIVE_CYCLE_STATES
            )
            if active and cycle["scope"] != scope and scope in ("full_history", "everything"):
                raise RuntimeError("Ein anderer Trainingsauftrag läuft bereits.")
            self.queue.set_meta("continuous", bool(continuous))
            self.queue.set_meta("scope", scope)
            self.queue.set_meta("all_models", bool(all_models))
            self.queue.set_meta("wait_for_quotes", bool(wait_for_quotes))
            self.queue.set_paused(False)
            if not active:
                self.start_cycle(scope=scope, all_models=all_models, continuous=continuous)
            self.queue.set_meta("enabled", True)
            self._last_snapshot = 0.0
            self.start_worker()
            self.queue.event(None, None, "info", "Autopilot gestartet.")
            return self.snapshot()

    def disable(self, *, cancel=True):
        with self.enable_lock:
            return self._disable(cancel=cancel)

    def _disable(self, *, cancel):
        self.queue.set_meta("enabled", False)
        self.queue.event(None, None, "warn", "Autopilot gestoppt.")
        if cancel:
            cycle = self.queue.latest_cycle()
            if cycle:
                current = next((job for job in self.queue.jobs(cycle_id=cycle["id"])
                                if job["state"] == RUNNING), None)
                if current:
                    self.queue.request_cancel(current["id"])
                self.queue.cancel_pending(cycle["id"])
                self.queue.update_cycle(cycle["id"], "STOPPED")
            if (self.app.models.snapshot().get("history") or {}).get("status") == "running":
                self.app.models.cancel_history()
        self._last_snapshot = 0.0
        return self.snapshot()

    def pause(self):
        self.queue.set_paused(True)
        return self.snapshot()

    def resume(self):
        self.queue.set_paused(False)
        self.queue.set_meta("enabled", True)
        self.start_worker()
        return self.snapshot()

    def cancel(self, job_id):
        if not self.queue.job(job_id):
            raise ValueError("Job nicht gefunden.")
        return self.queue.request_cancel(job_id)

    def start_cycle(self, *, scope=None, all_models=None, continuous=None):
        scope = scope or self.queue.get_meta("scope", "core")
        all_models = self.queue.get_meta("all_models", False) if all_models is None else all_models
        continuous = self.queue.get_meta("continuous", True) if continuous is None else continuous
        plan = {"full_history": ARCHIVE_TRAINING_JOBS, "everything": EVERYTHING_JOBS}.get(scope, CYCLE_JOBS)
        jobs = []
        for key, kind, resource, deps in plan:
            jobs.append({
                "key": key, "kind": kind, "resource": resource, "depends_on": list(deps),
                "payload": {"scope": "core" if key == "warmup" else scope,
                            "all_models": bool(all_models), "phase": key},
            })
        cycle_id, _ = self.queue.create_cycle(scope, bool(all_models), bool(continuous), jobs)
        self.queue.update_cycle(cycle_id, "RUNNING")
        self._last_snapshot = 0.0
        self.queue.event(None, cycle_id, "info", f"Zyklus gestartet ({scope}).")
        return cycle_id

    # ---------------------------------------------------------------- worker
    def _worker(self):
        while not self.stop_event.is_set():
            if self.swarm.pending() and self._run_swarm_if_idle():
                continue
            if not self.enabled:
                self.stop_event.wait(2)
                continue
            if self.queue.paused():
                self.stop_event.wait(2)
                continue
            cycle = self.queue.latest_cycle()
            if cycle is None:
                self.start_cycle()
                continue
            if self.queue.cycle_complete(cycle["id"]):
                state = self.queue.cycle_state(cycle["id"])
                if self._recurring_full(cycle):
                    self._repeat_full(cycle, state)
                    self.stop_event.wait(5)
                    continue
                if cycle["state"] != state:
                    self.queue.update_cycle(cycle["id"], state)
                if state == "FAILED":
                    self.queue.set_meta("continuous", False)
                    self.queue.event(None, cycle["id"], "error",
                                     "Zyklus fehlgeschlagen; weitere Zyklen pausiert.")
                    self.queue.set_meta("enabled", False)
                    continue
                if bool(self.queue.get_meta("continuous", True)):
                    cooldown = float(self.queue.get_meta("cooldown_seconds", 300))
                    self._cooldown_until = time() + cooldown
                    self.queue.event(None, cycle["id"], "info",
                                     f"Nächster Zyklus in {int(cooldown)} s ohne neuen Knopfdruck.")
                    while (not self.stop_event.is_set() and self.enabled
                           and time() < self._cooldown_until):
                        self.stop_event.wait(5)
                        if self.swarm.pending() and self._run_swarm_if_idle():
                            break
                    if self.enabled and not self.stop_event.is_set():
                        self.start_cycle()
                else:
                    self.queue.set_meta("enabled", False)
                continue
            if self._recurring_full(cycle):
                jobs = self.queue.jobs(cycle_id=cycle["id"], limit=200)
                wait_for_quotes = bool(self.queue.get_meta("wait_for_quotes", True))
                if (jobs and all(job["started_at"] is None for job in jobs)
                        and wait_for_quotes and not self._market_data_ready()):
                    self.stop_event.wait(5)
                    continue
            job = self.queue.claim()
            if job is None:
                self.stop_event.wait(2)
                continue
            self._execute(job)

    def _recurring_full(self, cycle):
        return (cycle.get("scope") == "everything" and cycle.get("state") != "STOPPED"
                and bool(self.queue.get_meta("continuous", True)))

    @staticmethod
    def _full_due_at(cycle, jobs, state):
        finished = max((job.get("finished_at") or 0 for job in jobs), default=0)
        finished = finished or cycle["created_at"]
        if state == "FAILED":
            return finished + FULL_RETRY_SECONDS
        return max(cycle["created_at"] + DAY_SECONDS, (int(finished) // DAY_SECONDS + 1) * DAY_SECONDS)

    def _market_data_ready(self):
        quotes = (getattr(self.app, "frame", {}) or {}).get("quotes") or ()
        now = time()
        return any(type(quote.get("ts")) in (int, float) and -1 <= now - quote["ts"] <= 8
                   for quote in quotes if isinstance(quote, dict))

    def _repeat_full(self, cycle, state):
        with self.enable_lock:
            latest = self.queue.latest_cycle()
            if (self.stop_event.is_set() or not self.enabled or self.queue.paused()
                    or not latest or latest["id"] != cycle["id"] or not self._recurring_full(latest)):
                return
            if latest["state"] != state:
                self.queue.update_cycle(cycle["id"], state)
            jobs = self.queue.jobs(cycle_id=cycle["id"], limit=200)
            if (time() >= self._full_due_at(cycle, jobs, state)
                    and self._research_state().get("status") != "running"
                    and (self._models().get("history") or {}).get("status") != "running"
                    and (not bool(self.queue.get_meta("wait_for_quotes", True))
                         or self._market_data_ready())):
                self.start_cycle(scope="everything", all_models=True, continuous=True)

    def _run_swarm_if_idle(self):
        lock = getattr(self.app, "lock", None)
        with (lock if lock is not None else nullcontext()):
            archive_busy = self._research_state().get("status") == "running"
            models_busy = (self._models().get("history") or {}).get("status") == "running"
            if archive_busy or models_busy:
                self.swarm.waiting()
                return False
            catalog = list(getattr(self.app, "frame", {}).get("catalog") or ())
            run = self.swarm.claim_pending()
        if run is None:
            return False
        self.swarm.run_claimed(run, catalog, self.stop_event.is_set)
        if hasattr(self.champions, "evaluate_swarm_run"):
            try:
                self.champions.evaluate_swarm_run(self.swarm.snapshot(run_id=run["id"], details=True))
            except (OSError, ValueError) as exc:
                self.queue.event(None, None, "warn", f"Schwarm-Champion-Auswertung übersprungen: {str(exc)[:200]}")
        self._last_snapshot = 0.0
        return True

    def _execute(self, job):
        self.queue.event(job["id"], job["cycle_id"], "info", f"{job['kind']} gestartet.")
        try:
            result = self._dispatch(job)
            if self.queue.cancellation_requested(job["id"]):
                self.queue.finish(job["id"], CANCELLED, result=result, error="Vom Nutzer abgebrochen.")
            else:
                self.queue.progress(job["id"], 100, "Abgeschlossen.")
                self.queue.finish(job["id"], COMPLETED, result=result)
        except JobCancelled as exc:
            self.queue.finish(job["id"], CANCELLED, error=str(exc))
        except Exception as exc:
            self.queue.event(job["id"], job["cycle_id"], "error", f"{job['kind']} fehlgeschlagen: {exc}")
            self.queue.finish(job["id"], FAILED, error=str(exc)[:900])
        finally:
            self.queue.unlock(job["id"])
            if self.queue.cancellation_requested(job["id"]):
                cycle = self.queue.job(job["id"])
                if cycle:
                    self.queue.cancel_pending(cycle["cycle_id"])

    def _dispatch(self, job):
        handlers = {
            "data_check": self._data_check,
            "research": self._research,
            "train": self._train,
            "train_core": self._train,
            "validate": self._validate,
            "research_gates": self._research_gates,
            "swarm": self._swarm,
            "paper_evaluate": self._paper,
            "ai_review": self._ai_review,
            "report": self._report,
            "activate": self._activate,
            "cleanup": self._cleanup,
            "archive_tail": self._archive_tail,
        }
        handler = handlers.get(job["kind"])
        if handler is None:
            raise ValueError(f"Unbekannter Job: {job['kind']}")
        return handler(job)

    def _check_cancel(self, job):
        if self.queue.cancellation_requested(job["id"]) or self.stop_event.is_set():
            raise JobCancelled("Autopilot wurde kontrolliert angehalten.")

    def _progress(self, job, percent, message):
        self.queue.heartbeat(job["id"])
        self.queue.progress(job["id"], percent, message)

    def _frame(self):
        lock = getattr(self.app, "lock", None)
        with (lock if lock is not None else nullcontext()):
            frame = dict(getattr(self.app, "frame", {}) or {})
            frame["quotes"] = list(frame.get("quotes") or ())
            frame["catalog"] = list(frame.get("catalog") or ())
        return frame

    def _research_state(self):
        return dict(getattr(self.app, "research", {}) or {})

    def _models(self):
        return self.app.models.snapshot()

    def _wait_research(self, job, *, cancel_if_owned=False, owned=False, limit=RESEARCH_TIMEOUT):
        started = monotonic()
        while self._research_state().get("status") == "running":
            self._check_cancel(job)
            if monotonic() - started > limit:
                raise RuntimeError("Research hat das Zeitlimit überschritten.")
            progress = (self._research_state().get("progress") or {}).get("percent", 0)
            self._progress(job, min(95.0, float(progress or 0)), "Research läuft.")
            sleep(2)

    # --------------------------------------------------------------- handlers
    def _data_check(self, job):
        frame = self._frame()
        report = _read_json(self.data_dir / "research_report.json") or {}
        fresh, reason = _report_fresh(self.data_dir / "research_report.json")
        universe = self.universe.snapshot(frame, force=True)
        disk = None
        try:
            usage = os.statvfs(str(self.data_dir)) if hasattr(os, "statvfs") else None
            if usage is not None:
                disk = {"free_bytes": usage.f_bavail * usage.f_frsize,
                        "total_bytes": usage.f_blocks * usage.f_frsize}
        except OSError:
            disk = None
        venues = frame.get("venues") or {}
        live = [name for name, status in venues.items()
                if isinstance(status, str) and status.startswith("Live")]
        result = {
            "quotes": len(frame.get("quotes") or ()),
            "catalog": len(frame.get("catalog") or ()),
            "venues_live": len(live),
            "research_fresh": fresh,
            "research_reason": reason,
            "report_timestamp": report.get("timestamp"),
            "universe": universe["summary"],
            "disk": disk,
        }
        if (job.get("payload") or {}).get("scope") == "everything":
            prepare = getattr(self.app, "_prepare_free_training_providers", None)
            if callable(prepare):
                try:
                    result["training_providers"] = prepare()
                except (ValueError, OSError) as exc:
                    self.queue.event(job["id"], job["cycle_id"], "warn",
                                     f"Provider-Vorbereitung übersprungen: {str(exc)[:180]}")
        self._progress(job, 100, "Datenquellen geprüft.")
        return result

    def _research(self, job):
        path = self.data_dir / "research_report.json"
        scope = (job.get("payload") or {}).get("scope") or "core"
        archive_scope = "all" if scope == "everything" else "recent"
        limit = EVERYTHING_TIMEOUT if scope == "everything" else RESEARCH_TIMEOUT
        fresh, reason = _report_fresh(path)
        self._progress(job, 5, f"Research-Prüfung: {reason}")
        if fresh:
            return {"skipped": True, "reason": reason, "scope": archive_scope,
                    "report": _read_json(path), "started_by_autopilot": False}
        state = self._research_state()
        owned = False
        if state.get("status") == "running":
            self.queue.event(job["id"], job["cycle_id"], "warn",
                             "Bestehender Research-Lauf wird abgewartet, nicht unterbrochen.")
        else:
            self.app._start_research(archive_scope)
            owned = True
            self.owned_research_job = job["id"]
        try:
            self._wait_research(job, owned=owned, limit=limit)
        except JobCancelled:
            if owned:
                cancel = getattr(self.app, "research_cancel", None)
                if cancel is not None:
                    cancel.set()
            self.owned_research_job = None
            raise
        self.owned_research_job = None
        state = self._research_state()
        if state.get("status") != "complete":
            raise RuntimeError(state.get("message") or "Research fehlgeschlagen.")
        report = _read_json(path) or {}
        return {
            "skipped": False, "started_by_autopilot": owned,
            "holdout_signals": report.get("holdout_signals"),
            "positive_after_delay": report.get("holdout_positive_after_delay"),
            "cleanup_verified": bool((report.get("cleanup") or {}).get("verified")),
            "timestamp": report.get("timestamp"),
        }

    def _wait_models(self, job, *, limit=TRAIN_TIMEOUT):
        started = monotonic()
        while True:
            self._check_cancel(job)
            history = self._models().get("history") or {}
            status = history.get("status")
            if status in (None, "idle", "complete", "error"):
                return history
            alive = getattr(self.app.models, "history_worker_alive", None)
            if callable(alive) and not alive():
                # Without this the job spins until the (up to 72 h) timeout even
                # though no thread is left that could ever finish the run.
                raise RuntimeError("Der Trainingsprozess endete ohne Abschlussstatus; "
                                   "der Lauf wird als Fehler gewertet.")
            if monotonic() - started > limit:
                raise RuntimeError("Training hat das Zeitlimit überschritten.")
            progress = (history.get("progress") or {}).get("percent", 0)
            phase = (history.get("progress") or {}).get("phase") or "Training"
            self._progress(job, min(95.0, float(progress or 0)), f"{phase} läuft.")
            sleep(2)

    def _train(self, job):
        payload = job.get("payload") or {}
        raw_scope = payload.get("scope") or "core"
        limit = EVERYTHING_TIMEOUT if raw_scope == "everything" else TRAIN_TIMEOUT
        # A foreign archive holds the exclusive staging lock, so the trainer
        # must wait instead of failing inside its staging workspace.
        self._wait_research(job, limit=limit)
        history = self._models().get("history") or {}
        if history.get("status") == "running":
            self._wait_models(job, limit=limit)
        self._check_cancel(job)
        scope = "full_history" if raw_scope == "everything" else raw_scope
        all_models = bool(payload.get("all_models"))
        self._progress(job, 5, f"Training startet ({scope}).")
        if self.app._start_strategy(scope, all_models) is False:
            raise RuntimeError("Der lokale Trainer hat den Auftrag nicht angenommen.")
        history = self._wait_models(job, limit=limit)
        if history.get("status") == "error":
            log_tail = ""
            try:
                log_tail = (self.data_dir / "models" / "train.log").read_text(
                    encoding="utf-8", errors="replace")[-700:]
            except OSError:
                pass
            raise RuntimeError((history.get("message") or "Training fehlgeschlagen.") + " " + log_tail)
        if history.get("status") != "complete":
            raise RuntimeError("Der lokale Trainer lieferte keinen abgeschlossenen Bericht.")
        report = history.get("report") or {}
        result = {
            "scope": scope,
            "requested_scope": raw_scope,
            "all_models": all_models,
            "qualified": bool(report.get("qualified")),
            "markets": len(report.get("markets") or ()),
            "models_trained": report.get("models_trained"),
            "cleanup_verified": bool((report.get("cleanup") or {}).get("verified")),
            "ledger_runs": len(history.get("ledger") or ()),
            "report_ts": report.get("ts"),
        }
        self._progress(job, 100, "Training abgeschlossen.")
        return result

    def _validate(self, job):
        history = self._models().get("history") or {}
        report = history.get("report") or _read_json(self.data_dir / "models" / "crypto_daily.json")
        if not isinstance(report, dict):
            raise RuntimeError("Kein Trainingsbericht zur Validierung.")
        champion = self.champions.evaluate_report(report)
        live = (self._models().get("live") or {})
        discrimination = ChampionStore.discrimination(live)
        markets = []
        label_quality = []
        for market in report.get("markets") or ():
            if isinstance(market, dict):
                markets.append({"symbol": market.get("symbol"),
                                "qualified": bool(market.get("qualified"))})
                counts = {}
                for fold in market.get("folds") or ():
                    for key, value in (fold.get("labels") or {}).items():
                        if isinstance(value, int):
                            counts[key] = counts.get(key, 0) + value
                total = sum(counts.values())
                dominant = max(counts.values()) / total if total else 1.0
                if total and (len(counts) < 2 or dominant > 0.95):
                    label_quality.append({"symbol": market.get("symbol"),
                                          "classes": len(counts), "dominant_share": round(dominant, 4)})
        result = {
            "qualified": bool(report.get("qualified")),
            "markets": markets,
            "qualified_markets": [item["symbol"] for item in markets if item["qualified"]],
            "not_qualified": [item["symbol"] for item in markets if not item["qualified"]],
            "champion": champion,
            "live_model": discrimination,
            "label_quality": {"not_discriminative": label_quality,
                              "checked_markets": len(markets)},
            "cleanup_verified": bool((report.get("cleanup") or {}).get("verified")),
        }
        self._progress(job, 100, "Walk-Forward validiert.")
        return result

    def _research_gates(self, job):
        """Run the local twelve-gate review on the same historical dataset."""
        self._progress(job, 2, "Research-Gates werden geprüft.")
        from tools.research_gates import run

        result = run(self.data_dir, write=True)
        self._check_cancel(job)
        summary = result.get("summary") or {}
        gates = summary.get("gates") or {}
        self._progress(job, 100, "Research-Gates abgeschlossen.")
        return {"status": result.get("status"), "gates": result.get("gates"),
                "errors": result.get("errors"), "report": result.get("report"),
                "rotation_passes": gates.get("rotation_passes"),
                "rotation_risk_passes": gates.get("rotation_risk_passes"),
                "pead_survives": gates.get("pead_survives"),
                "world_qualified": gates.get("world_qualified")}

    def _swarm(self, job):
        self._progress(job, 2, "Strategie-Schwarm wird eingeplant.")
        try:
            run_id = self.swarm.start(candidate_budget=SWARM_BUDGET_EVERYTHING)
        except RuntimeError as exc:
            self.queue.event(job["id"], job["cycle_id"], "warn", f"Schwarm übersprungen: {exc}")
            return {"skipped": True, "reason": str(exc)[:300]}
        catalog = list(self._frame().get("catalog") or ())
        run = self.swarm.claim_pending()
        if run is not None:
            self._progress(job, 5, "Strategie-Schwarm prüft alle EUR-Spotmärkte.")
            self.swarm.run_claimed(run, catalog, self.stop_event.is_set)
        snapshot = self.swarm.snapshot(run_id=run_id)
        status = snapshot.get("status")
        self._check_cancel(job)
        if status == "FAILED":
            raise RuntimeError(snapshot.get("error") or "Strategie-Schwarm fehlgeschlagen.")
        if hasattr(self.champions, "evaluate_swarm_run"):
            try:
                self.champions.evaluate_swarm_run(self.swarm.snapshot(run_id=run_id, details=True))
            except (OSError, ValueError) as exc:
                self.queue.event(job["id"], job["cycle_id"], "warn",
                                 f"Schwarm-Champion-Auswertung übersprungen: {str(exc)[:200]}")
        totals = snapshot.get("totals") or {}
        self._progress(job, 100, "Strategie-Schwarm abgeschlossen.")
        return {"run_id": run_id, "status": status, "markets": totals.get("markets"),
                "screened": totals.get("screened"),
                "holdout_evaluated": totals.get("holdout_evaluated"),
                "passed_at_25": totals.get("passed_at_25"),
                "top": (snapshot.get("top_candidates") or [])[:5]}

    def _archive_tail(self, job):
        """Start the deep all-archive pass after the cycle, without blocking it."""
        self._check_cancel(job)
        if self.queue.get_meta("continuous", False):
            report = _read_json(self.data_dir / "research_report.json") or {}
            latest = _sample_days(datetime.now(timezone.utc), 1)[0].isoformat()
            if ((report.get("scope") or {}).get("mode") == "all"
                    and (report.get("cleanup") or {}).get("verified")
                    and latest in (report.get("holdout_dates") or ())):
                self._progress(job, 100, "Das öffentliche Monatsarchiv ist bereits geprüft.")
                return {"started": False, "reused": True, "sample_day": latest}
        with (getattr(self.app, "lock", None) or nullcontext()):
            self._check_cancel(job)
            started = self._research_state().get("status") != "running"
            if started:
                self.app._start_research("all")
                self.archive_tail_cancel = getattr(self.app, "research_cancel", None)
        if not started:
            self._progress(job, 100, "Archivlauf läuft bereits im Hintergrund.")
            return {"started": False, "reason": "Archivlauf läuft bereits."}
        self._progress(job, 100, "Tiefer Archivlauf im Hintergrund gestartet.")
        return {"started": True, "scope": "all", "blocking": False}

    def _owned_archive_active(self):
        return (self.archive_tail_cancel is not None
                and self.archive_tail_cancel is getattr(self.app, "research_cancel", None)
                and self._research_state().get("status") == "running")

    def cancel_owned(self):
        """Stop only the work this pipeline owns, never foreign archive work."""
        cycle = self.queue.latest_cycle()
        if cycle is None:
            return False
        jobs = self.queue.jobs(cycle_id=cycle["id"], limit=200)
        active = [job for job in jobs if job["state"] in (QUEUED, RUNNING)]
        owns_archive = self._owned_archive_active()
        if not active and not owns_archive and not (self.enabled and self._recurring_full(cycle)):
            return False
        owns_swarm = any(job["kind"] == "swarm" and job["state"] in (QUEUED, RUNNING) for job in active)
        owns_research = self.owned_research_job is not None
        self.disable(cancel=True)
        if owns_archive:
            self.archive_tail_cancel.set()
        if owns_research and self._research_state().get("status") == "running":
            cancel = getattr(self.app, "research_cancel", None)
            if cancel is not None:
                cancel.set()
        if owns_swarm:
            self.swarm.cancel()
        self.owned_research_job = None
        return True

    def _activate(self, job):
        lock = getattr(self.app, "lock", None)
        with (lock if lock is not None else nullcontext()):
            already = bool(getattr(self.app, "running", False))
            if not already and hasattr(self.app, "_set_running"):
                self.app._set_running(True)
            allocation = self.app._allocation_snapshot()
        self._progress(job, 100, "Papierhandel ist aktiv. Modellberichte stehen im Training.")
        return {"paper_running": True, "already_running": already,
                "allocated_eur": allocation.get("allocated_eur"),
                "eligible_pairs": allocation.get("eligible_count")}

    def _paper(self, job):
        with (getattr(self.app, "lock", None) or nullcontext()):
            account = self.app.account.snapshot()
            qualification = self.app._qualification_snapshot()
            gate = self.app._live_gate_snapshot()
            allocation = self.app._allocation_snapshot()
        stats = qualification.get("stats") or {}
        champion = self.champions.summary()
        fixture = _read_json(self.data_dir / "autopilot" / "fixture.json") or {}
        result = {
            "equity_eur": account.get("equity_eur"),
            "pnl_eur": account.get("pnl_eur"),
            "drawdown_pct": account.get("max_drawdown_pct"),
            "trades": account.get("trade_count", 0),
            "cycles": stats.get("closed_cycles", 0),
            "qualification_advantage_eur": qualification.get("advantage_eur"),
            "live_ready": bool(gate.get("live_ready")),
            "gates": [{key: item.get(key) for key in ("id", "passed", "detail")}
                      for item in gate.get("gates", [])],
            "candidate": champion.get("best"),
            "candidate_approved": bool((champion.get("best") or {}).get("approved")),
            "allocation_eur": allocation.get("allocated_eur"),
            "mechanically_tested": bool(fixture.get("ok")),
            "historically_qualified": bool(champion.get("champions")),
            "forward_qualified": bool(gate.get("live_ready")),
            "promotion_allowed": bool(gate.get("live_ready"))
                                 and bool((champion.get("best") or {}).get("approved")),
        }
        self._progress(job, 100, "Paper- und Gate-Status erfasst.")
        return result

    def _ai_review(self, job):
        history = self._models().get("history") or {}
        report = history.get("report") or {}
        scope = (job.get("payload") or {}).get("scope")
        free_only = scope == "everything"
        cleanup = report.get("cleanup") or {}
        payload = {
            "report": {
                "qualified": report.get("qualified"),
                "markets": [{"symbol": m.get("symbol"), "qualified": m.get("qualified")}
                            for m in (report.get("markets") or ()) if isinstance(m, dict)][:8],
                "cleanup_verified": bool(cleanup.get("verified")),
                "models": report.get("models_trained"),
            },
            "live_model": self.champions.summary().get("not_discriminative"),
            "champions": {key: best.get(key) for key in ("symbol", "source", "qualified", "score_eur")}
            if (best := self.champions.summary().get("best")) else None,
            "rules": "PAPER_ONLY; keine echten Orders, keine Auszahlungen, keine Gate-Änderung.",
        }
        options = {"free_only": True} if free_only else {}
        try:
            result = self.router.review(payload, **options)
        except (RouterError, ValueError, OSError) as exc:
            self.queue.event(job["id"], job["cycle_id"], "warn", f"KI-Review übersprungen: {exc}")
            return {"skipped": True, "reason": str(exc)[:400]}
        try:
            council = self.council.deliberate(payload, **options)
        except (OSError, ValueError, TypeError) as exc:
            council = {"consensus": None, "error": str(exc)[:300], "order_permission": False}
        verdict = result["data"]
        record = getattr(self.app, "_record_pipeline_review", None)
        if free_only and callable(record):
            record(result)
        target = self.data_dir / "autopilot" / "ai_review.json"
        try:
            target.write_text(json.dumps({"provider": result.get("provider"),
                                          "model": result.get("model"),
                                          "verdict": verdict, "council": council,
                                          "ts": time()},
                                         ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        return {"skipped": False, "provider": result.get("provider"),
                "model": result.get("model"), "verdict": verdict,
                "council": {"consensus": council.get("consensus"),
                            "votes": council.get("votes"),
                            "order_permission": False}}

    def _paper_summary(self):
        try:
            account = self.app.account.snapshot()
        except Exception:
            account = {}
        return {"equity_eur": account.get("equity_eur"), "trades": account.get("trade_count", 0),
                "drawdown_pct": account.get("max_drawdown_pct")}

    def _cleanup(self, job):
        research_running = self._research_state().get("status") == "running"
        cleanup = self.lifecycle.cleanup(staging_allowed=not research_running)
        backup = self.lifecycle.backup()
        result = {"cleanup": cleanup, "backup": backup}
        # The final report was written before cleanup by design; patch it with
        # the verified cleanup audit so READY includes the lifecycle evidence.
        try:
            target = self.output / "cycles" / f"{job['cycle_id']}.json"
            if target.is_file():
                report = json.loads(target.read_text(encoding="utf-8"))
                report.setdefault("results", {})["cleanup"] = result
                # The report snapshot was written before this cleanup job
                # finished, so its job table would otherwise still say
                # "report RUNNING / cleanup QUEUED" after a READY cycle.  Patch
                # the final terminal state only after cleanup itself succeeded.
                final_jobs = self._job_rows(
                    self.queue.jobs(cycle_id=job["cycle_id"], limit=100),
                    "cleanup", "Bereinigung und Backup abgeschlossen.")
                report["jobs"] = final_jobs
                report["ready"] = all(row["state"] == COMPLETED for row in final_jobs)
                target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                (self.output / "latest.json").write_text(
                    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        except (OSError, ValueError):
            pass
        self._progress(job, 100, "Bereinigung und Backup abgeschlossen.")
        return result

    def _report(self, job):
        cycle_id = job["cycle_id"]
        cycle = self.queue.cycle(cycle_id) or {}
        jobs = self.queue.jobs(cycle_id=cycle_id, limit=100)
        results = {}
        for item in jobs:
            if item.get("result"):
                value = item["result"]
                if isinstance(value, str):
                    try:
                        value = json.loads(value)
                    except (ValueError, TypeError):
                        value = None
                results[item["kind"]] = value
        candidate = self.champions.summary().get("best")
        # The report is written from inside its own handler.  Its database row
        # is still RUNNING at this instant; the snapshot must nevertheless show
        # the terminal state it is about to receive, exactly like cleanup does.
        job_rows = self._job_rows(jobs, "report", "Zyklusbericht gespeichert.")
        report = {
            "version": 2,
            "cycle_id": cycle_id,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": "PAPER_ONLY",
            "scope": cycle.get("scope"),
            "all_models": bool(cycle.get("all_models")),
            "synthetic": False,
            "candidate": candidate,
            "jobs": job_rows,
            "results": results,
            "ready": all(item["state"] == COMPLETED for item in jobs
                         if item.get("kind") != "report") if jobs else False,
        }
        self._normalize_report(report)
        directory = self.output / "cycles"
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{cycle_id}.json"
        pending = target.with_suffix(".tmp")
        pending.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(target)
        latest = self.output / "latest.json"
        latest.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            with (self.output / "history.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({
                    "cycle_id": cycle_id, "generated_at": report["generated_at"],
                    "scope": report["scope"], "ready": report["ready"],
                    "qualified": (results.get("validate") or {}).get("qualified"),
                    "trades": (results.get("paper_evaluate") or {}).get("trades"),
                }, ensure_ascii=False) + "\n")
        except OSError:
            pass
        self.queue.update_cycle(cycle_id, "READY" if report["ready"] else "RUNNING")
        self._progress(job, 100, "Zyklusbericht gespeichert.")
        return {"path": target.relative_to(self.data_dir).as_posix(),
                "ready": report["ready"], "qualified": report["ready"] and bool(
                    (results.get("validate") or {}).get("qualified"))}

    def latest_report(self):
        """Return the saved cycle report with an explicit approval boundary.

        Reports written before the candidate-status fix do not contain the
        top-level approval fields.  Normalising here keeps the download/API
        honest without rewriting historical evidence files.
        """
        payload = _read_json(self.output / "latest.json")
        if not isinstance(payload, dict):
            return None
        return self._normalize_report(payload)

    @classmethod
    def normalize_saved_reports(cls, data_dir, *, queue=None):
        """Repair terminal job states and candidate fields in saved reports.

        ``latest.json`` and every cycle file can be written just before the
        report/cleanup handler has finished.  The job database is authoritative
        for those states; normalize both files through the same report path so
        a historical report cannot keep a stale ``report=RUNNING`` forever.
        """
        data_dir = Path(data_dir)
        output = data_dir / "autopilot"
        queue = queue or JobQueue(output / "jobs.db", recover=False)
        paths = [output / "latest.json", *sorted((output / "cycles").glob("*.json"))]
        changed = []
        for path in paths:
            payload = _read_json(path)
            if not isinstance(payload, dict):
                continue
            actual = (queue.jobs(cycle_id=payload.get("cycle_id"), limit=100)
                      if payload.get("cycle_id") else [])
            if actual:
                payload["jobs"] = [
                    {key: item.get(key) for key in _JOB_SNAPSHOT_FIELDS}
                    for item in actual
                ]
                payload["ready"] = all(
                    item["state"] == COMPLETED for item in payload["jobs"])
            elif payload.get("ready") is True:
                # A report from an older database may have no job rows left.
                # If it was already marked ready, only terminalize the two
                # jobs that can legitimately be mid-write in the snapshot.
                for row in payload.get("jobs") or ():
                    if (row.get("kind") in {"report", "cleanup"}
                            and row.get("state") != COMPLETED):
                        row.update(state=COMPLETED, progress=100.0,
                                   message="Zyklusbericht abgeschlossen.",
                                   error=None,
                                   finished_at=row.get("finished_at") or time())
                payload["ready"] = all(
                    row.get("state") == COMPLETED
                    for row in payload.get("jobs") or ())
            cls._normalize_report(payload)
            rendered = json.dumps(payload, ensure_ascii=False, indent=2)
            if not path.is_file() or path.read_text(encoding="utf-8") != rendered:
                pending = path.with_suffix(".tmp")
                pending.write_text(rendered, encoding="utf-8")
                pending.replace(path)
                changed.append(path)
        return changed

    @staticmethod
    def _job_rows(jobs, completed_kind, message):
        """Snapshot jobs and show the handler's own job as terminal."""
        rows = []
        for item in jobs:
            row = {key: item.get(key) for key in _JOB_SNAPSHOT_FIELDS}
            if row.get("kind") == completed_kind:
                row.update(state=COMPLETED, progress=100.0, message=message,
                           error=None, finished_at=row.get("finished_at") or time())
            rows.append(row)
        return rows

    @staticmethod
    def _normalize_report(payload):
        """Normalize the candidates that are actually stored in a report.

        Historical reports keep their recorded candidate identity.  Only a
        genuine swarm candidate is forced into the non-approved state; other
        candidates keep their recorded approval fields for future gate work.
        """
        results = payload.get("results")
        if not isinstance(results, dict):
            results = payload["results"] = {}
        paper = results.get("paper_evaluate")
        paper = paper if isinstance(paper, dict) else {}
        validate = results.get("validate")
        validate = validate if isinstance(validate, dict) else {}
        champion = validate.get("champion")
        champion = champion if isinstance(champion, dict) else {}

        paper_candidate = ChampionStore.public_candidate(paper.get("candidate"))
        champion_candidate = ChampionStore.public_candidate(champion.get("best"))
        if paper_candidate:
            paper["candidate"] = paper_candidate
        if champion_candidate:
            champion["best"] = champion_candidate

        candidate = (ChampionStore.public_candidate(payload.get("candidate"))
                     or paper_candidate or champion_candidate)
        promotion_allowed = bool(paper.get("promotion_allowed")) and bool(
            (candidate or {}).get("approved"))
        if paper:
            paper["promotion_allowed"] = promotion_allowed
        if champion:
            markets = champion.get("markets")
            champion["champions"] = ChampionStore.qualified_count(
                markets if isinstance(markets, dict) else {})
            if isinstance(markets, dict):
                champion["candidates"] = sum(
                    1 for item in markets.values()
                    if isinstance(item, dict) and item.get("source") == "strategy_swarm")
        payload["approval_status"] = ("approved" if promotion_allowed
                                       else "not_approved")
        payload["promotion_allowed"] = promotion_allowed
        payload["candidate"] = candidate
        payload["candidate_status"] = ((candidate or {}).get("status") or "none")
        return payload

    # -------------------------------------------------------------- snapshot
    def snapshot(self):
        now = time()
        if self._cache is not None and now - self._last_snapshot < 1.0:
            return self._cache
        payload = self.queue.snapshot()
        current = payload.get("current") or {}
        cycle = payload.get("cycle") or {}
        jobs = [
            {key: item.get(key) for key in _JOB_SNAPSHOT_FIELDS}
            for item in (payload.get("jobs") or ())
        ]
        cycle_jobs = self.queue.jobs(cycle_id=cycle["id"], limit=200) if cycle else []
        total = len(cycle_jobs)
        done = sum(1 for item in cycle_jobs if item["state"] in (COMPLETED, FAILED, CANCELLED))
        waiting_for_data = False
        next_cycle_at = None
        if cycle and payload["enabled"] and not payload["paused"] and self._recurring_full(cycle):
            wait_for_quotes = bool(self.queue.get_meta("wait_for_quotes", True))
            if total and total == done:
                next_cycle_at = self._full_due_at(cycle, cycle_jobs, payload["state"])
                waiting_for_data = (wait_for_quotes and now >= next_cycle_at
                                    and not self._market_data_ready())
            elif cycle_jobs and all(job["started_at"] is None for job in cycle_jobs):
                waiting_for_data = wait_for_quotes and not self._market_data_ready()
        finished = payload["state"] == "READY" and not payload["continuous"]
        result = {
            "enabled": payload["enabled"] and not finished,
            "paused": payload["paused"],
            "archive_running": self._owned_archive_active(),
            "waiting_for_data": waiting_for_data,
            "next_cycle_at": next_cycle_at,
            "continuous": payload["continuous"],
            "state": payload["state"],
            "cycle": cycle,
            "current": {
                "kind": current.get("kind"), "state": current.get("state"),
                "progress": current.get("progress"), "message": current.get("message"),
                "id": current.get("id"),
            } if current else None,
            "progress": {"done": done, "total": total,
                         "percent": round(100 * done / total, 1) if total else 0},
            "jobs": jobs,
            "events": payload.get("events"),
            "candidate": self.champions.summary().get("best"),
            "next_cycle_in": max(0, round((next_cycle_at or self._cooldown_until) - now)),
        }
        self._cache = result
        self._last_snapshot = now
        return result
