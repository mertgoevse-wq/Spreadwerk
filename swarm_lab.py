"""Durable, CPU-only population research. Raw bars never enter this ledger."""
from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re
import sqlite3
from threading import Event, Lock
from time import monotonic
from uuid import uuid4

DEFAULT_BUDGET = 300_000
MAX_BUDGET = 424_800
CAPITALS = (25, 100, 1_000, 25_000)
VENUES = ("Binance", "Bitvavo", "Bitstamp", "Coinbase")
ACTIVE = ("QUEUED", "RUNNING", "CANCELLING")
RECIPE = "spot-daily-swarm-v4"


def _best_holdout(report):
    """Extract the top holdout candidate summary at 25 EUR for compact storage."""
    best = None
    best_rank = None
    for row in report.get("holdout") or ():
        if not isinstance(row, dict):
            continue
        res25 = (row.get("results") or {}).get("25")
        if not isinstance(res25, dict) or "ending_eur" not in res25:
            continue
        stress25 = (row.get("stress_results") or {}).get("25") or {}
        passed = bool((row.get("paper_evidence") or {}).get("25") is True)
        ending = float(res25["ending_eur"])
        stress_ending = float(stress25["ending_eur"]) if "ending_eur" in stress25 else None
        rank = (passed, ending, stress_ending if stress_ending is not None else float("-inf"))
        if best_rank is None or rank > best_rank:
            best_rank = rank
            best = {
                "key": row.get("key"),
                "family": row.get("family"),
                "parameters": row.get("parameters"),
                "ending_eur": res25["ending_eur"],
                "realized_net_pnl_eur": res25.get("realized_net_pnl_eur"),
                "stress_ending_eur": stress25.get("ending_eur"),
                "over_passive_eur": res25.get("over_passive_eur"),
                "over_trend_eur": res25.get("over_trend_eur"),
                "round_trips": res25.get("round_trips"),
                "max_drawdown_pct": res25.get("max_drawdown_pct"),
                "passed_at_25": passed,
            }
    return best


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, default=str)


def _request(candidate_budget=DEFAULT_BUDGET, symbols=None, start=None, end=None):
    if type(candidate_budget) is not int or not 1 <= candidate_budget <= MAX_BUDGET:
        raise ValueError(f"Kandidatenbudget muss zwischen 1 und {MAX_BUDGET} liegen.")
    if symbols is not None:
        if not isinstance(symbols, list) or not 1 <= len(symbols) <= 100:
            raise ValueError("Symbole als Liste mit 1 bis 100 EUR-Spotpaaren angeben.")
        if any(not isinstance(s, str) or not re.fullmatch(r"[A-Z0-9]{1,30}EUR", s) for s in symbols):
            raise ValueError("Ungültiges EUR-Spotpaar.")
        symbols = sorted(set(symbols))
    if (start is None) != (end is None):
        raise ValueError("Start und Ende gemeinsam angeben.")
    if start is not None:
        if not all(isinstance(d, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) for d in (start, end)):
            raise ValueError("Datumsformat YYYY-MM-DD erwartet.")
        if not date(2009, 1, 3) <= date.fromisoformat(start) < date.fromisoformat(end):
            raise ValueError("Ungültiger Zeitraum.")
    return dict(candidate_budget=candidate_budget, symbols=symbols, start=start, end=end)


def _longest_contiguous(bars):
    first, best_start, best_end = 0, 0, 0
    for index, bar in enumerate(bars):
        if index and bar.start != bars[index - 1].end:
            first = index
        if index + 1 - first >= best_end - best_start:
            best_start, best_end = first, index + 1
    return bars[best_start:best_end]


class SwarmLab:
    def __init__(self, data_dir):
        directory = data_dir / "swarm"
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "ledger.db"
        self._lock = Lock()
        self.running = Event()
        with closing(self._connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, status TEXT NOT NULL, request TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    progress TEXT NOT NULL DEFAULT '{}', coverage TEXT,
                    manifest TEXT, error TEXT
                );
                CREATE TABLE IF NOT EXISTS markets (
                    run_id TEXT NOT NULL, market TEXT NOT NULL, signature TEXT,
                    result TEXT NOT NULL, summary TEXT NOT NULL,
                    PRIMARY KEY(run_id, market)
                );
                CREATE INDEX IF NOT EXISTS swarm_market_signature ON markets(signature);
                CREATE TABLE IF NOT EXISTS holdout_claims (
                    market TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
                    run_id TEXT NOT NULL, claimed_at TEXT NOT NULL,
                    PRIMARY KEY(market, start, end)
                );
            """)
            db.execute("UPDATE runs SET status='QUEUED' WHERE status='RUNNING'")
            db.execute("UPDATE runs SET status='CANCELLED' WHERE status='CANCELLING'")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def start(self, **options):
        request = _request(**options)
        with self._lock, closing(self._connect()) as db, db:
            active = db.execute("SELECT id,request FROM runs WHERE status IN (?,?,?)", ACTIVE).fetchone()
            if active:
                if active["request"] != _json(request):
                    raise RuntimeError("Ein anderer Schwarm-Lauf ist bereits eingeplant oder aktiv.")
                return active["id"]
            run_id, stamp = uuid4().hex, _stamp()
            db.execute("INSERT INTO runs(id,status,request,created_at,updated_at) VALUES (?,?,?,?,?)",
                       (run_id, "QUEUED", _json(request), stamp, stamp))
            return run_id

    def cancel(self):
        with self._lock, closing(self._connect()) as db, db:
            return bool(db.execute("""
                UPDATE runs SET status=CASE status WHEN 'QUEUED' THEN 'CANCELLED' ELSE 'CANCELLING' END,
                    updated_at=? WHERE status IN ('QUEUED','RUNNING')
            """, (_stamp(),)).rowcount)

    def snapshot(self, *, run_id=None, details=False):
        with closing(self._connect()) as db:
            if run_id is None:
                run = db.execute("SELECT * FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
            else:
                run = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if run is None:
                return {"status": "IDLE", "candidate_budget_default": DEFAULT_BUDGET, "top_candidates": []}
            summaries = db.execute("SELECT market, summary FROM markets WHERE run_id=? ORDER BY market",
                                   (run["id"],)).fetchall()
        result = dict(run)
        result.pop("manifest")
        for key in ("request", "progress", "coverage"):
            result[key] = json.loads(result[key]) if result[key] is not None else None
        markets = [json.loads(row["summary"]) for row in summaries]
        result["totals"] = {key: sum(entry.get(key, 0) for entry in markets) for key in (
            "bars", "screened", "finalists", "holdout_evaluated", "passed_at_25", "reused", "failed")}
        result["totals"]["markets"] = len(markets)
        result["observed_from"] = min((item["data_from"] for item in markets if item.get("data_from")), default=None)
        result["observed_until"] = max((item["data_until"] for item in markets if item.get("data_until")), default=None)
        result["candidate_budget_default"] = DEFAULT_BUDGET
        result["mode"] = "PAPER_ONLY"
        top_candidates = [
            {
                "market": entry.get("market"),
                "data_from": entry.get("data_from"),
                "data_until": entry.get("data_until"),
                **entry["best_holdout"],
            }
            for entry in markets
            if isinstance(entry.get("best_holdout"), dict)
        ]
        top_candidates.sort(
            key=lambda item: (
                bool(item.get("passed_at_25") is True),
                float(item.get("ending_eur") or 0.0),
                float(item.get("stress_ending_eur") or 0.0),
            ),
            reverse=True,
        )
        result["top_candidates"] = top_candidates[:10]
        if not details:
            result.pop("coverage")
        else:
            result["markets"] = markets
        return result

    def market_report(self, market, run_id=None):
        run = self.snapshot(run_id=run_id)
        with closing(self._connect()) as db:
            row = db.execute("SELECT result FROM markets WHERE run_id=? AND market=?",
                             (run.get("id"), market)).fetchone()
        return json.loads(row["result"]) if row else None

    def pending(self):
        with closing(self._connect()) as db:
            return db.execute("SELECT 1 FROM runs WHERE status='QUEUED'").fetchone() is not None

    def waiting(self):
        self._update_queued("waiting", "Wartet auf den laufenden Archiv- oder Modelllauf.")

    def _update_queued(self, phase, message):
        with closing(self._connect()) as db, db:
            payload = _json(dict(phase=phase, message=message))
            db.execute("UPDATE runs SET progress=?,updated_at=? WHERE status='QUEUED' AND progress<>?",
                       (payload, _stamp(), payload))

    def _update(self, run_id, **fields):
        fields["updated_at"] = _stamp()
        params = [*fields.values(), run_id]
        with closing(self._connect()) as db, db:
            db.execute("UPDATE runs SET " + ",".join(f"{key}=?" for key in fields) + " WHERE id=?", params)

    def _cancelled(self, run_id):
        with closing(self._connect()) as db:
            return db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()[0] == "CANCELLING"

    def _claim_holdout(self, run_id, market, start, end):
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM holdout_claims WHERE market=? AND start<? AND end>?",
                          (market, end, start)).fetchone():
                return False
            db.execute("INSERT INTO holdout_claims VALUES(?,?,?,?,?)", (market, start, end, run_id, _stamp()))
            return True

    def _last_holdout_end(self, market):
        with closing(self._connect()) as db:
            return db.execute("SELECT MAX(end) FROM holdout_claims WHERE market=?", (market,)).fetchone()[0]

    def _cached(self, signature):
        with closing(self._connect()) as db:
            row = db.execute("SELECT run_id,summary FROM markets WHERE signature=? ORDER BY rowid ASC LIMIT 1",
                             (signature,)).fetchone()
        return (row["run_id"], json.loads(row["summary"])) if row else None

    def _record(self, run_id, market, signature, result, **summary):
        with closing(self._connect()) as db, db:
            db.execute("INSERT INTO markets VALUES(?,?,?,?,?)",
                       (run_id, market, signature, _json(result), _json(dict(market=market, **summary))))

    def _finish(self, run_id, status, error=None):
        with closing(self._connect()) as db, db:
            db.execute("""
                UPDATE runs SET status=CASE WHEN status='CANCELLING' THEN 'CANCELLED' ELSE ? END,
                    updated_at=?, error=? WHERE id=?
            """, (status, _stamp(), error, run_id))

    def claim_pending(self):
        with self._lock, closing(self._connect()) as db, db:
            run = db.execute("SELECT * FROM runs WHERE status='QUEUED' LIMIT 1").fetchone()
            if run is None:
                return None
            db.execute("UPDATE runs SET status='RUNNING',updated_at=? WHERE id=?", (_stamp(), run["id"]))
        self.running.set()
        return run

    def run_claimed(self, run, catalog, stopping):
        run_id = run["id"]
        next_cancel_check, cancelled = 0, False

        def cancel():
            nonlocal next_cancel_check, cancelled
            now = monotonic()
            if now >= next_cancel_check and not cancelled:
                cancelled = self._cancelled(run_id)
                next_cancel_check = now + 0.25
            return cancelled or stopping()

        try:
            status = self._run(run, catalog, cancel)
            self._finish(run_id, "QUEUED" if stopping() else status)
        except Exception as exc:
            self._finish(run_id, "QUEUED" if stopping() else "FAILED", str(exc)[:700])
        finally:
            self.running.clear()

    def _run(self, run, catalog, cancel):
        from mass_data import discover_plans

        run_id, request = run["id"], json.loads(run["request"])
        self._update(run_id, error=None,
                     progress=_json(dict(phase="discovery", message="Öffentliche Archive werden ermittelt.")))
        discovery = discover_plans(symbols=request["symbols"], catalog=catalog, venues=VENUES,
                                   include_historical=True, cancel=cancel)
        plans = {plan.key: plan for plan in discovery.plans}
        if run["manifest"]:
            manifest = json.loads(run["manifest"])
        else:
            eligible = sorted(key for key, plan in plans.items() if plan.rules is not None)
            if not eligible:
                self._update(run_id, coverage=_json(discovery.coverage))
                raise ValueError("Keine ausführbaren EUR-Spotarchive mit bekannten Marktregeln gefunden.")
            base, remainder = divmod(request["candidate_budget"], len(eligible))
            manifest = {key: {"budget": base + int(index < remainder),
                              "start": request["start"] or str(plans[key].start),
                              "end": request["end"] or str(plans[key].end)}
                        for index, key in enumerate(eligible)}
            self._update(run_id, manifest=_json(manifest), coverage=_json(discovery.coverage))
        completed = {item["market"] for item in self.snapshot(run_id=run_id, details=True)["markets"]}
        for market, planned in manifest.items():
            if cancel():
                return "CANCELLED"
            if market in completed:
                continue
            count = len(completed)

            def progress(phase, message, **detail):
                self._update(run_id, progress=_json(dict(phase=phase, message=message, market=market,
                                                         markets_completed=count, markets_total=len(manifest),
                                                         requested_start=planned["start"],
                                                         requested_end=planned["end"], **detail)))

            plan = plans.get(market)
            if not planned["budget"]:
                self._record(run_id, market, None, {}, status="NO_BUDGET")
            elif plan is None or plan.rules is None:
                self._record(run_id, market, None, {}, status="SOURCE_UNAVAILABLE", failed=1)
            else:
                try:
                    self._evaluate(run_id, plan, planned, cancel, progress)
                except Exception as exc:
                    if cancel():
                        return "CANCELLED"
                    error = str(exc)[:500]
                    self._record(run_id, market, None, {"error": error}, status="FAILED", failed=1, error=error)
            if cancel():
                return "CANCELLED"
            completed.add(market)
        totals = self.snapshot(run_id=run_id)["totals"]
        self._update(run_id, progress=_json(dict(phase="complete", markets_completed=len(completed),
                                                markets_total=len(manifest))))
        if not (totals["screened"] or totals["reused"]):
            return "NO_EVIDENCE"
        unavailable = any(discovery.coverage.get(venue, {}).get("status") == "unavailable" for venue in VENUES)
        return "PARTIAL" if unavailable or totals["failed"] else "COMPLETE"

    def _evaluate(self, run_id, plan, planned, cancel, progress):
        from mass_data import fetch_market
        from swarm_evaluator import evaluate_swarm

        progress("download", "Tageskerzen werden aus dem öffentlichen Archiv gelesen.")
        data = fetch_market(plan, start=planned["start"], end=planned["end"], cancel=cancel)
        if cancel():
            return
        provenance = data.provenance
        bars = _longest_contiguous(data.bars)
        signature = sha256(_json([RECIPE, plan.key, planned["budget"], data.rules,
                                  provenance["data_sha256"]]).encode()).hexdigest()
        source_dates = dict(data_from=provenance.get("observed_start"), data_until=provenance.get("observed_end"))
        cached = self._cached(signature)
        if cached:
            source_run, summary = cached
            reused_extra = {"best_holdout": summary["best_holdout"]} if isinstance(summary.get("best_holdout"), dict) else {}
            self._record(run_id, plan.key, None, {"source_run": source_run, "provenance": provenance},
                         status="REUSED", reused=1, bars=summary["bars"], source_run=source_run,
                         **source_dates, **reused_extra)
            return
        last_update = 0.0

        def evaluator_progress(event):
            nonlocal last_update
            now = monotonic()
            if now - last_update >= 0.5:
                last_update = now
                progress("evaluation", "Kandidaten werden geprüft.", bars=len(data.bars),
                         evaluation=event, **source_dates)

        evaluator_progress({"phase": "start"})
        report = evaluate_swarm(
            bars, data.rules, candidate_count=planned["budget"], capitals=CAPITALS,
            selection_capital=25_000, finalist_count=min(32, max(4, planned["budget"] // 250)),
            progress=evaluator_progress, cancel=cancel,
            claim_holdout=lambda start, end: not cancel() and self._claim_holdout(run_id, plan.key, start, end),
            holdout_not_before=self._last_holdout_end(plan.key),
        )
        if cancel():
            return
        counts = report["counts"]
        status = report["status"]
        persist_signature = signature if status in {"COMPLETE", "NO_FINALISTS", "HOLDOUT_WITHHELD",
                                                    "NO_HOLDOUT_CANDIDATES"} else None
        self._record(run_id, plan.key, persist_signature,
                     dict(recipe=RECIPE, provenance=provenance, evaluation=report,
                          bars_used=len(bars), bars_excluded_for_gaps=len(data.bars) - len(bars),
                          raw_storage="memory_only", provider_calls=0),
                     status=status, bars=len(data.bars), screened=counts.get("screened", 0),
                     finalists=counts.get("finalists_evaluated", 0), holdout_evaluated=counts.get("holdout_evaluated", 0),
                     passed_at_25=sum(row.get("paper_evidence", {}).get("25") is True for row in report.get("holdout", ())),
                     failed=int(status in {"INSUFFICIENT_DATA", "DEPENDENCY_UNAVAILABLE"}),
                     best_holdout=_best_holdout(report), **source_dates)
