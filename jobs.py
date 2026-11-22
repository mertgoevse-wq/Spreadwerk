"""Persistent queue for research and training jobs.

The queue is deliberately small: SQLite stores jobs, dependencies, resource
leases and an append-only event log. Long-running handlers live in
``autopilot.py``; this module only guarantees ordering, persistence and
crash recovery.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import sqlite3
from pathlib import Path
from threading import RLock
from time import time
from uuid import uuid4

QUEUED = "QUEUED"
RUNNING = "RUNNING"
PAUSED = "PAUSED"
FAILED = "FAILED"
COMPLETED = "COMPLETED"
CANCELLED = "CANCELLED"
STATES = (QUEUED, RUNNING, PAUSED, FAILED, COMPLETED, CANCELLED)
TERMINAL = frozenset({FAILED, COMPLETED, CANCELLED})
SCHEMA_VERSION = 1
STALE_LOCK_SECONDS = 120.0


def _now():
    return time()


def _iso(timestamp):
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


class JobQueue:
    """Thread-safe queue. One instance per data directory."""

    def __init__(self, path: Path, *, recover: bool = False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.recover = bool(recover)
        self._migrate()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=15000")
        return connection

    def _migrate(self):
        with self.lock, closing(self._connect()) as db, db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError("Die Autopilot-Datenbank ist neuer als diese Anwendung.")
            if version < 1:
                db.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS cycles (
                        id TEXT PRIMARY KEY,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        state TEXT NOT NULL,
                        scope TEXT NOT NULL,
                        all_models INTEGER NOT NULL DEFAULT 0,
                        continuous INTEGER NOT NULL DEFAULT 1
                    );
                    CREATE TABLE IF NOT EXISTS jobs (
                        id TEXT PRIMARY KEY,
                        cycle_id TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        state TEXT NOT NULL,
                        priority INTEGER NOT NULL DEFAULT 100,
                        resource TEXT,
                        depends_on TEXT NOT NULL DEFAULT '',
                        payload TEXT NOT NULL DEFAULT '{}',
                        result TEXT,
                        error TEXT,
                        attempts INTEGER NOT NULL DEFAULT 0,
                        max_attempts INTEGER NOT NULL DEFAULT 1,
                        progress REAL NOT NULL DEFAULT 0,
                        message TEXT,
                        created_at REAL NOT NULL,
                        started_at REAL,
                        finished_at REAL,
                        heartbeat REAL,
                        cancel_requested INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE INDEX IF NOT EXISTS jobs_cycle_state ON jobs(cycle_id, state);
                    CREATE TABLE IF NOT EXISTS locks (
                        name TEXT PRIMARY KEY,
                        job_id TEXT NOT NULL,
                        acquired_at REAL NOT NULL,
                        heartbeat REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts REAL NOT NULL,
                        job_id TEXT,
                        cycle_id TEXT,
                        level TEXT NOT NULL,
                        message TEXT NOT NULL,
                        data TEXT
                    );
                    CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
                    CREATE TABLE IF NOT EXISTS meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    """
                )
                db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            # Recovery is an explicit startup action.  Opening the database
            # from a status reader or another worker must never requeue a job
            # that is still executing in the owning process.
            if self.recover:
                self._recover_locked(db)

    @staticmethod
    def _recover_locked(db):
        """A restart cannot adopt in-process handlers: requeue them once."""
        now = _now()
        rows = db.execute("SELECT id, cycle_id FROM jobs WHERE state=?", (RUNNING,)).fetchall()
        for row in rows:
            db.execute(
                "UPDATE jobs SET state=?, started_at=NULL, heartbeat=NULL, message=? WHERE id=?",
                (QUEUED, "Nach Neustart zur Wiederaufnahme eingeplant.", row["id"]),
            )
            db.execute(
                "INSERT INTO events(ts, job_id, cycle_id, level, message) VALUES (?, ?, ?, ?, ?)",
                (now, row["id"], row["cycle_id"], "warn", "Laufender Job nach Neustart erneut eingereiht."),
            )
        db.execute("DELETE FROM locks")
        for row in db.execute("SELECT id FROM cycles WHERE state=?", ("RUNNING",)).fetchall():
            db.execute("UPDATE cycles SET state=?, updated_at=? WHERE id=?",
                       ("QUEUED", now, row["id"]))

    # ------------------------------------------------------------------ meta
    def get_meta(self, key, default=None):
        with self.lock, closing(self._connect()) as db:
            row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return row["value"]

    def set_meta(self, key, value):
        payload = json.dumps(value, ensure_ascii=False)
        with self.lock, closing(self._connect()) as db, db:
            db.execute("INSERT INTO meta(key, value) VALUES (?, ?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, payload))

    def paused(self):
        return bool(self.get_meta("paused", False))

    def set_paused(self, value):
        self.set_meta("paused", bool(value))
        self.event(None, None, "info", "Autopilot pausiert." if value else "Autopilot fortgesetzt.")

    # ---------------------------------------------------------------- cycles
    def create_cycle(self, scope="core", all_models=False, continuous=True, jobs=None):
        """Insert a cycle and its jobs in one transaction.

        ``jobs`` entries use ``key``, ``kind``, optional ``resource``,
        ``depends_on`` (list of keys), ``payload`` and ``priority``.
        """
        cycle_id = uuid4().hex
        now = _now()
        ids = {}
        with self.lock, closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO cycles(id, created_at, updated_at, state, scope, all_models, continuous) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cycle_id, now, now, RUNNING, scope, int(bool(all_models)), int(bool(continuous))),
            )
            for index, item in enumerate(jobs or ()):
                job_id = uuid4().hex
                key = item.get("key") or item["kind"]
                ids[key] = job_id
                db.execute(
                    "INSERT INTO jobs(id, cycle_id, kind, state, priority, resource, depends_on, payload, "
                    "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        job_id, cycle_id, item["kind"], QUEUED, int(item.get("priority", 100 + index)),
                        item.get("resource"), "",
                        json.dumps(item.get("payload") or {}, ensure_ascii=False), now,
                    ),
                )
            for item in jobs or ():
                key = item.get("key") or item["kind"]
                deps = [ids[dep] for dep in item.get("depends_on") or () if dep in ids]
                if deps:
                    db.execute("UPDATE jobs SET depends_on=? WHERE id=?",
                               (",".join(deps), ids[key]))
        self.event(None, cycle_id, "info", "Autopilot-Zyklus eingeplant.")
        return cycle_id, ids

    def update_cycle(self, cycle_id, state):
        with self.lock, closing(self._connect()) as db, db:
            db.execute("UPDATE cycles SET state=?, updated_at=? WHERE id=?", (state, _now(), cycle_id))

    def cycle(self, cycle_id):
        with self.lock, closing(self._connect()) as db:
            row = db.execute("SELECT * FROM cycles WHERE id=?", (cycle_id,)).fetchone()
        return dict(row) if row else None

    def latest_cycle(self):
        with self.lock, closing(self._connect()) as db:
            row = db.execute("SELECT * FROM cycles ORDER BY created_at DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------ jobs
    def enqueue(self, cycle_id, kind, *, key=None, resource=None, depends_on=(), payload=None,
                priority=100):
        job_id = uuid4().hex
        now = _now()
        deps = ",".join(depends_on)
        with self.lock, closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO jobs(id, cycle_id, kind, state, priority, resource, depends_on, payload, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (job_id, cycle_id, kind, QUEUED, int(priority), resource, deps,
                 json.dumps(payload or {}, ensure_ascii=False), now),
            )
        return job_id

    def jobs(self, cycle_id=None, limit=100):
        query = "SELECT * FROM jobs"
        params = []
        if cycle_id:
            query += " WHERE cycle_id=?"
            params.append(cycle_id)
        query += " ORDER BY created_at DESC, priority ASC LIMIT ?"
        params.append(int(limit))
        with self.lock, closing(self._connect()) as db:
            rows = db.execute(query, params).fetchall()
        return [self._decode(row) for row in rows]

    @staticmethod
    def _decode(row):
        item = dict(row)
        for key in ("payload", "result"):
            value = item.get(key)
            if isinstance(value, str) and value:
                try:
                    item[key] = json.loads(value)
                except ValueError:
                    pass
        return item

    def job(self, job_id):
        with self.lock, closing(self._connect()) as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._decode(row) if row else None

    def _dependencies_ready(self, db, job):
        deps = [item for item in (job["depends_on"] or "").split(",") if item]
        if not deps:
            return True
        marks = ",".join("?" for _ in deps)
        rows = db.execute(f"SELECT state FROM jobs WHERE id IN ({marks})", deps).fetchall()
        return len(rows) == len(deps) and all(row["state"] == COMPLETED for row in rows)

    def _blocked_dependency(self, db, job):
        deps = [item for item in (job["depends_on"] or "").split(",") if item]
        if not deps:
            return False
        marks = ",".join("?" for _ in deps)
        rows = db.execute(f"SELECT state FROM jobs WHERE id IN ({marks})", deps).fetchall()
        return any(row["state"] in (FAILED, CANCELLED) for row in rows)

    def _lease(self, db, resource, job_id):
        if not resource:
            return True
        now = _now()
        db.execute("DELETE FROM locks WHERE heartbeat < ?", (now - STALE_LOCK_SECONDS,))
        try:
            db.execute("INSERT INTO locks(name, job_id, acquired_at, heartbeat) VALUES (?, ?, ?, ?)",
                       (resource, job_id, now, now))
        except sqlite3.IntegrityError:
            return False
        return True

    def claim(self):
        """Return the next runnable job or None. Leases are atomic."""
        if self.paused():
            return None
        with self.lock, closing(self._connect()) as db, db:
            rows = db.execute(
                "SELECT * FROM jobs WHERE state=? ORDER BY priority ASC, created_at ASC LIMIT 40",
                (QUEUED,),
            ).fetchall()
            for row in rows:
                job = dict(row)
                if self._blocked_dependency(db, job):
                    db.execute("UPDATE jobs SET state=?, finished_at=?, error=? WHERE id=?",
                               (CANCELLED, _now(), "Vorgängerjob fehlgeschlagen.", job["id"]))
                    continue
                if not self._dependencies_ready(db, job):
                    continue
                if not self._lease(db, job["resource"], job["id"]):
                    continue
                now = _now()
                db.execute(
                    "UPDATE jobs SET state=?, started_at=?, heartbeat=?, attempts=attempts+1, "
                    "message=? WHERE id=?",
                    (RUNNING, now, now, "Läuft.", job["id"]),
                )
                job.update(state=RUNNING, started_at=now, heartbeat=now, attempts=job["attempts"] + 1)
                return self._decode(job)
        return None

    def heartbeat(self, job_id):
        now = _now()
        with self.lock, closing(self._connect()) as db, db:
            db.execute("UPDATE jobs SET heartbeat=? WHERE id=? AND state=?", (now, job_id, RUNNING))
            db.execute("UPDATE locks SET heartbeat=? WHERE job_id=?", (now, job_id))

    def progress(self, job_id, percent, message=None):
        value = max(0.0, min(100.0, float(percent)))
        with self.lock, closing(self._connect()) as db, db:
            db.execute("UPDATE jobs SET progress=?, message=? WHERE id=?",
                       (value, message, job_id))

    def finish(self, job_id, state, *, result=None, error=None):
        if state not in TERMINAL:
            raise ValueError("Ungültiger Endzustand")
        now = _now()
        with self.lock, closing(self._connect()) as db, db:
            db.execute(
                "UPDATE jobs SET state=?, finished_at=?, heartbeat=NULL, progress=?, result=?, error=? "
                "WHERE id=?",
                (state, now, 100.0 if state == COMPLETED else 0.0,
                 json.dumps(result, ensure_ascii=False) if result is not None else None,
                 error, job_id),
            )
            db.execute("DELETE FROM locks WHERE job_id=?", (job_id,))
        self.event(job_id, None, "error" if state == FAILED else "info",
                   f"Job {state}." + (f" {error}" if error else ""))

    def request_cancel(self, job_id):
        with self.lock, closing(self._connect()) as db, db:
            db.execute("UPDATE jobs SET cancel_requested=1 WHERE id=? AND state IN (?, ?)",
                       (job_id, QUEUED, RUNNING))
            row = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row and row["state"] == QUEUED:
                db.execute("UPDATE jobs SET state=?, finished_at=?, error=? WHERE id=?",
                           (CANCELLED, _now(), "Vom Nutzer abgebrochen.", job_id))
        self.event(job_id, None, "warn", "Abbruch angefordert.")
        return bool(row)

    def cancellation_requested(self, job_id):
        with self.lock, closing(self._connect()) as db:
            row = db.execute("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,)).fetchone()
        return bool(row and row["cancel_requested"])

    def cancel_pending(self, cycle_id):
        with self.lock, closing(self._connect()) as db, db:
            db.execute("UPDATE jobs SET state=?, finished_at=?, error=? WHERE cycle_id=? AND state=?",
                       (CANCELLED, _now(), "Zyklus abgebrochen.", cycle_id, QUEUED))

    def unlock(self, job_id):
        with self.lock, closing(self._connect()) as db, db:
            db.execute("DELETE FROM locks WHERE job_id=?", (job_id,))

    def cycle_complete(self, cycle_id):
        with self.lock, closing(self._connect()) as db:
            rows = db.execute("SELECT state FROM jobs WHERE cycle_id=?", (cycle_id,)).fetchall()
        return bool(rows) and all(row["state"] in TERMINAL for row in rows)

    @staticmethod
    def _state_from_jobs(jobs):
        if not jobs:
            return "IDLE"
        if any(job["state"] == FAILED for job in jobs):
            return "FAILED"
        if all(job["state"] == COMPLETED for job in jobs):
            return "READY"
        if any(job["state"] == CANCELLED for job in jobs):
            # A stop the user asked for is not a failure. Reporting it as
            # FAILED left the panel showing "Fehlgeschlagen" long after the
            # run had ended, although nothing was running any more.
            return "STOPPED"
        if any(job["state"] == RUNNING for job in jobs):
            return "RUNNING"
        return "QUEUED"

    def cycle_state(self, cycle_id):
        return self._state_from_jobs(self.jobs(cycle_id=cycle_id, limit=500))

    # --------------------------------------------------------------- events
    def event(self, job_id, cycle_id, level, message, data=None):
        payload = json.dumps(data, ensure_ascii=False) if data is not None else None
        with self.lock, closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO events(ts, job_id, cycle_id, level, message, data) VALUES (?, ?, ?, ?, ?, ?)",
                (_now(), job_id, cycle_id, level, str(message)[:500], payload),
            )

    def events(self, limit=40, cycle_id=None):
        query = "SELECT * FROM events"
        params = []
        if cycle_id:
            query += " WHERE cycle_id=?"
            params.append(cycle_id)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with self.lock, closing(self._connect()) as db:
            rows = db.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def snapshot(self):
        """Return one internally consistent view of the latest cycle.

        Reading the running job and the cycle state in separate queries made a
        finishing report visible as RUNNING while the job list already showed
        COMPLETED.  Derive both from the same job rows instead.
        """
        cycle = self.latest_cycle()
        jobs = self.jobs(cycle_id=cycle["id"], limit=100) if cycle else self.jobs(limit=12)
        current = next((job for job in jobs if job["state"] == RUNNING), None)
        state = self._state_from_jobs(jobs) if cycle else "IDLE"
        if cycle:
            # The stored row can lag behind its jobs (a stop does not rewrite it).
            # Report both under the state derived from the jobs so the payload
            # never claims FAILED for work the user simply stopped.
            cycle = {**cycle, "state": state}
        return {
            "enabled": bool(self.get_meta("enabled", False)),
            "paused": self.paused(),
            "continuous": bool(self.get_meta("continuous", True)),
            "cycle": cycle,
            "current": current,
            "jobs": jobs[:12],
            "events": self.events(limit=12),
            "state": state,
        }
