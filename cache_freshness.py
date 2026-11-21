"""Shared freshness and provenance checks for research caches.

A file's modification time says when it was copied, not when its data was
fetched.  Research caches therefore carry a ``source`` and an ISO
``fetched_at`` timestamp.  This module is the single policy gate used by the
SEC, ECB and licensed-input readers: a missing, wrong-source, undated or
too-old cache is never presented as fresh.

Freshness does not make a strategy profitable or approved.  It only prevents
an old cache from silently passing a data-quality gate.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path


def _timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.astimezone(UTC)


def inspect_cache(path, *, max_age_seconds, expected_source=None, now=None):
    """Return a conservative description of a JSON cache's age and origin.

    ``fresh`` is true only for a readable file with a valid timestamp no older
    than ``max_age_seconds`` and (when required) the expected source label.
    """
    path = Path(path)
    moment = now or datetime.now(UTC)
    if isinstance(moment, (int, float)):
        moment = datetime.fromtimestamp(float(moment), UTC)
    elif moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    else:
        moment = moment.astimezone(UTC)
    result = {
        "path": str(path),
        "exists": path.is_file(),
        "status": "missing",
        "source": None,
        "expected_source": expected_source,
        "source_ok": False,
        "fetched_at": None,
        "age_seconds": None,
        "max_age_seconds": int(max_age_seconds),
        "fresh": False,
        "stale": True,
        "error": None,
    }
    if not result["exists"]:
        result["error"] = "Cache fehlt."
        return result
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        result["status"] = "invalid"
        result["error"] = str(exc)[:180]
        return result
    if not isinstance(payload, dict):
        result["status"] = "invalid"
        result["error"] = "Cache ist kein JSON-Objekt."
        return result
    source = payload.get("source")
    result["source"] = source if isinstance(source, str) else None
    if expected_source is not None:
        result["source_ok"] = result["source"] == expected_source
    else:
        result["source_ok"] = bool(result["source"])
    fetched = _timestamp(payload.get("fetched_at"))
    result["fetched_at"] = fetched.isoformat() if fetched else None
    if not result["source_ok"]:
        result["status"] = "source_mismatch"
        result["error"] = f"Erwartete Quelle {expected_source!r}."
        return result
    if fetched is None:
        result["status"] = "undated"
        result["error"] = "fetched_at fehlt oder ist kein gültiger Zeitstempel."
        return result
    age = (moment - fetched).total_seconds()
    result["age_seconds"] = round(age, 1)
    if age < -300:
        result["status"] = "future"
        result["error"] = "fetched_at liegt in der Zukunft."
        return result
    if age > max_age_seconds:
        result["status"] = "stale"
        result["error"] = "Cache ist älter als die erlaubte Frist."
        return result
    result["status"] = "fresh"
    result["fresh"] = True
    result["stale"] = False
    return result
