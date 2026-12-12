"""Small, dependency-free liveness file for the service and its watchdog.

The service writes ``data/ops/heartbeat.json`` every few seconds.  The
watchdog reads it to tell "process alive but stuck" apart from "process gone".
A failed write must never break a paper tick, so every function here swallows
I/O errors and returns ``None``.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

OPS_DIR = "ops"
SERVICE_NAME = "service"
WATCHDOG_NAME = "watchdog"
STALE_SECONDS = 120.0


def ops_dir(data_dir) -> Path:
    return Path(data_dir) / OPS_DIR


def path(data_dir, name: str = SERVICE_NAME) -> Path:
    return ops_dir(data_dir) / f"{name}-heartbeat.json"


def write(data_dir, payload: dict | None = None, *, name: str = SERVICE_NAME) -> dict | None:
    """Write the heartbeat atomically; return what was written."""
    body = dict(payload or {})
    body.setdefault("ts", time.time())
    body.setdefault("pid", os.getpid())
    target = path(data_dir, name)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        pending = target.with_suffix(".tmp")
        pending.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
        pending.replace(target)
    except OSError:
        return None
    return body


def read(data_dir, *, name: str = SERVICE_NAME) -> dict | None:
    try:
        payload = json.loads(path(data_dir, name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def age(data_dir, *, name: str = SERVICE_NAME, now: float | None = None) -> float | None:
    payload = read(data_dir, name=name)
    stamp = payload.get("ts") if payload else None
    if not isinstance(stamp, (int, float)):
        return None
    return max(0.0, (now or time.time()) - float(stamp))


def is_stale(data_dir, *, name: str = SERVICE_NAME, limit: float = STALE_SECONDS,
             now: float | None = None) -> bool:
    value = age(data_dir, name=name, now=now)
    return value is None or value > limit


def clear(data_dir, *, name: str = SERVICE_NAME) -> bool:
    try:
        path(data_dir, name).unlink(missing_ok=True)
    except OSError:
        return False
    return True
