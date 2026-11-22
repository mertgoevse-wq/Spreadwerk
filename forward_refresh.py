"""Daily post-UTC-close refresh for the pre-registered carry forward test.

The exchange daily candle closes at 00:00 UTC.  This scheduler refreshes the
three registered symbols after that boundary, writes the normal report and
keeps a small state file so a failed refresh or an aborted candidate is still
visible after a restart.  It never edits the registration, never places an
order and never promotes a policy.
"""
from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Lock, Thread

from carry_forward import CANDIDATES, review, write_report

LOG = logging.getLogger("spreadwerk.forward")
STATE_NAME = "refresh-state.json"
REFRESH_HOUR_UTC = 0
REFRESH_MINUTE_UTC = 15
RETRY_SECONDS = 30 * 60


def _now():
    return datetime.now(UTC)


def state_path(data_dir):
    return Path(data_dir) / "forward-test" / STATE_NAME


def next_run(now=None, *, hour=REFRESH_HOUR_UTC, minute=REFRESH_MINUTE_UTC):
    """Return the next UTC boundary strictly after ``now``."""
    now = now or _now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target


def _read_state(data_dir):
    try:
        payload = json.loads(state_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_state(data_dir, payload):
    path = state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(path)


def _moment(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=UTC)


class ForwardRefresh:
    """Run the carry forward review once per UTC day, shortly after close."""

    def __init__(self, data_dir, *, hour=REFRESH_HOUR_UTC, minute=REFRESH_MINUTE_UTC):
        self.data_dir = Path(data_dir)
        self.hour = int(hour)
        self.minute = int(minute)
        self._stop = Event()
        self._lock = Lock()
        self._thread = None
        self.state = _read_state(self.data_dir)

    def due(self, now=None):
        """True when today's post-close refresh has not succeeded yet."""
        now = now or _now()
        boundary = now.replace(hour=self.hour, minute=self.minute, second=0, microsecond=0)
        if now < boundary:
            return False
        success = _moment(self.state.get("last_success_at"))
        if success is not None and success >= boundary:
            return False
        attempt = _moment(self.state.get("last_attempt_at"))
        if attempt is not None and attempt >= boundary and (now - attempt).total_seconds() < RETRY_SECONDS:
            return False
        return True

    def run_once(self, now=None):
        """Refresh, evaluate and persist; returns the report payload."""
        moment = now or _now()
        with self._lock:
            try:
                payload = review(self.data_dir, allow_fetch=True, refresh=True, now=moment)
                write_report(self.data_dir, payload)
                status = payload.get("status")
                aborts = list(payload.get("abort_candidates") or ())
                errors = payload.get("errors") or {}
                warnings = payload.get("warnings") or {}
                error = "; ".join(f"{key}: {value}" for key, value in errors.items()) or None
                warning = "; ".join(f"{key}: {value}" for key, value in warnings.items()) or None
            except Exception as exc:  # keep the scheduler alive and record the reason
                payload = {
                    "status": "error", "mode": "PAPER_ONLY",
                    "promotion_allowed": False, "orders": 0,
                    "error": f"{type(exc).__name__}: {str(exc)[:240]}",
                }
                status, aborts, error, warning = "error", [], payload["error"], None
            last_success = self.state.get("last_success_at")
            if status != "error":
                last_success = moment.isoformat(timespec="seconds")
            self.state = {
                "last_attempt_at": moment.isoformat(timespec="seconds"),
                "last_success_at": last_success,
                "last_status": status,
                "last_error": error,
                "last_warning": warning,
                "abort_candidates": aborts,
                "closed_trades": payload.get("closed_trades"),
                "next_run_at": next_run(moment, hour=self.hour, minute=self.minute).isoformat(timespec="seconds"),
                "promotion_allowed": False,
                "orders": 0,
            }
            _write_state(self.data_dir, self.state)
        if aborts:
            LOG.warning("Carry-Forward-Abbruch: %s", ", ".join(aborts))
        elif status == "error":
            LOG.error("Carry-Forward-Refresh fehlgeschlagen: %s", error)
        return payload

    def snapshot(self):
        with self._lock:
            state = dict(self.state)
            state.update({
                "running": bool(self._thread and self._thread.is_alive()),
                "boundary_utc": f"{self.hour:02d}:{self.minute:02d}",
                "symbols": list(CANDIDATES),
                "promotion_allowed": False,
                "orders": 0,
            })
            return state

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = Thread(target=self._loop, name="carry-forward-refresh", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _loop(self):
        while not self._stop.is_set():
            try:
                if self.due():
                    self.run_once()
            except Exception:
                LOG.exception("Carry-Forward-Zeitplan fehlgeschlagen")
            self._stop.wait(30)
