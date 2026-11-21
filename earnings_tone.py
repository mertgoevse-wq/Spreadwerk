"""Earnings-call tone and guidance, gated on point-in-time transcripts.

An earnings surprise is a price/earnings-event proxy, not a transcript.  This
module accepts only a licensed transcript archive with an ``available_at``
timestamp for every call.  No transcript is reconstructed from a later news
article, no call text is forward-filled, and no FinBERT score is invented.

The score is intentionally a transparent research lexicon: positive/negative
language plus explicit guidance direction.  It is a feature, not a trained
sentiment model.  A high-tone call is held for a fixed window starting at the
next open after the transcript becomes available; a low-tone call is reported
separately and never silently treated as a short.

Input shape (``data/global/transcripts.json``)::

    {"source": "licensed transcript archive",
     "transcripts": [
       {"symbol": "AAPL", "call_date": "2024-02-01T21:30:00+00:00",
        "available_at": "2024-02-01T22:05:00+00:00", "text": "..."}]}
"""
from __future__ import annotations

import json
import math
import re
from bisect import bisect_left, bisect_right
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean

from cache_freshness import inspect_cache
from probability import block_bootstrap_probability

TRANSCRIPTS_FILE = "transcripts.json"
MAX_BYTES = 32 * 1024 * 1024
HOLD_BARS = 20
COSTS_BPS = 20.0
MIN_CALLS = 6
HOLDOUT_SHARE = 0.40
# Transcript archives are refreshed manually; stale files stay research-only.
MAX_CACHE_AGE = 30 * 24 * 3600

POSITIVE = (
    "strong", "growth", "grew", "record", "improved", "improving", "robust",
    "demand", "expanded", "expansion", "ahead", "confident", "momentum",
    "profitable", "upside", "accelerating", "healthy", "outperform",
)
NEGATIVE = (
    "weak", "decline", "declined", "declining", "soft", "softness", "pressure",
    "headwind", "headwinds", "challenging", "lower", "reduced", "slowdown",
    "uncertain", "cautious", "impairment", "shortfall", "below", "difficult",
)
GUIDANCE_UP = (
    "raise guidance", "raised guidance", "raise outlook", "raised outlook",
    "increase guidance", "increased guidance", "reaffirm guidance",
    "reaffirmed guidance", "above prior", "higher than expected",
)
GUIDANCE_DOWN = (
    "lower guidance", "lowered guidance", "cut guidance", "cuts guidance",
    "reduce outlook", "reduced outlook", "below prior", "withdraw guidance",
    "suspend guidance", "lower than expected",
)
WORD = re.compile(r"[a-z][a-z'-]+")


def _parse_time(value):
    try:
        stamp = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is None:
        return None
    return stamp.astimezone(UTC)


def score_text(text):
    """Return transparent lexical tone/guidance features in [-1, 1]."""
    if not isinstance(text, str) or not text.strip():
        return {"tone": 0.0, "guidance": 0.0, "positive": 0, "negative": 0,
                "guidance_up": 0, "guidance_down": 0, "words": 0,
                "model": "transparent-lexicon"}
    lowered = " ".join(text.casefold().split())
    words = WORD.findall(lowered)
    positive = sum(1 for word in words if word in POSITIVE)
    negative = sum(1 for word in words if word in NEGATIVE)
    guidance_up = sum(lowered.count(phrase) for phrase in GUIDANCE_UP)
    guidance_down = sum(lowered.count(phrase) for phrase in GUIDANCE_DOWN)
    tone = (positive - negative) / (positive + negative + 2)
    guidance = (guidance_up - guidance_down) / (guidance_up + guidance_down + 1)
    return {"tone": round(tone, 6), "guidance": round(guidance, 6),
            "positive": positive, "negative": negative,
            "guidance_up": guidance_up, "guidance_down": guidance_down,
            "words": len(words), "model": "transparent-lexicon"}


def load_transcripts(data_dir):
    path = Path(data_dir) / "global" / TRANSCRIPTS_FILE
    freshness = inspect_cache(path, max_age_seconds=MAX_CACHE_AGE)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("Transkriptdatei zu groß.")
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        return {"present": False, "source": None, "rows": [],
                "errors": {str(path): str(exc)[:160]}, "path": str(path),
                "freshness": freshness}
    raw = payload.get("transcripts") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        return {"present": False, "source": None, "rows": [],
                "errors": {str(path): "transcripts fehlt"}, "path": str(path),
                "freshness": freshness}
    rows, errors = [], {}
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            errors[f"transcript-{index}"] = "kein Objekt"
            continue
        symbol = str(item.get("symbol") or "").strip().upper()
        available = _parse_time(item.get("available_at"))
        call = _parse_time(item.get("call_date"))
        text = item.get("text")
        if not symbol or available is None or call is None or not isinstance(text, str):
            errors[f"transcript-{index}"] = "Symbol, Zeitstempel oder Text fehlt"
            continue
        if available < call:
            errors[f"transcript-{index}"] = "available_at vor call_date"
            continue
        rows.append({"symbol": symbol, "call_date": call, "available_at": available,
                     "text": text, **score_text(text)})
    rows.sort(key=lambda row: (row["available_at"], row["symbol"]))
    return {"present": bool(rows), "source": payload.get("source"), "rows": rows,
            "errors": errors, "path": str(path), "freshness": freshness}


def _market_map(bars):
    return {datetime.fromtimestamp(bar.start, UTC).date().isoformat(): bar.close
            for bar in bars}


def _entry_index(bars, available):
    stamps = [bar.start for bar in bars]
    # The signal is known at available_at.  Enter at the next open, never at a
    # price that was already printed before the transcript was available.
    index = bisect_right(stamps, int(available.timestamp()))
    return index if index < len(bars) - HOLD_BARS - 1 else None


def evaluate_call(row, bars, market_bars, *, hold=HOLD_BARS, costs_bps=COSTS_BPS):
    entry = _entry_index(bars, row["available_at"])
    if entry is None:
        return None
    exit_ = entry + hold
    if exit_ >= len(bars) or bars[entry].open <= 0 or bars[exit_].open <= 0:
        return None
    gross = bars[exit_].open / bars[entry].open - 1
    net = gross - 2 * costs_bps / 10_000
    market = _market_map(market_bars)
    entry_day = datetime.fromtimestamp(bars[entry - 1].start, UTC).date().isoformat()
    exit_day = datetime.fromtimestamp(bars[exit_].start, UTC).date().isoformat()
    if not market.get(entry_day) or not market.get(exit_day):
        return None
    benchmark = market[exit_day] / market[entry_day] - 1
    return {"symbol": row["symbol"], "available_at": row["available_at"].isoformat(),
            "entry": datetime.fromtimestamp(bars[entry].start, UTC).date().isoformat(),
            "exit": exit_day, "entry_index": entry, "exit_index": exit_,
            "gross_pct": round(gross * 100, 4), "net_pct": round(net * 100, 4),
            "market_pct": round(benchmark * 100, 4),
            "excess_pct": round((net - benchmark) * 100, 4),
            "tone": row["tone"], "guidance": row["guidance"],
            "signal": "high_tone" if row["tone"] > 0 else "low_tone"}


def _metrics(rows):
    if not rows:
        return None
    values = [row["excess_pct"] / 100 for row in rows]
    equity, peak, drawdown = 1.0, 1.0, 0.0
    for value in values:
        equity *= 1 + value
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    return {"calls": len(rows), "mean_excess_pct": round(fmean(values) * 100, 4),
            "total_excess_pct": round((equity - 1) * 100, 4),
            "hit_rate": round(sum(1 for value in values if value > 0) / len(values), 4),
            "max_drawdown_pct": round(drawdown * 100, 4),
            "probability_positive": block_bootstrap_probability(values, block=2)}


def review(data_dir, data, world):
    loaded = load_transcripts(data_dir)
    fresh = bool((loaded.get("freshness") or {}).get("fresh"))
    if not loaded["present"]:
        return {"status": "insufficient_data", "mode": "PAPER_ONLY",
                "reason": "Keine punkt-in-Zeit-Transkripte vorhanden.",
                "required_file": str(Path(data_dir) / "global" / TRANSCRIPTS_FILE),
                "errors": loaded["errors"], "freshness": loaded.get("freshness"),
                "data_fresh": fresh, "promotion_allowed": False,
                "gates": {"data_present": False, "data_fresh": fresh,
                          "tone_measured": False}}
    market_bars = world.series("^GSPC")
    rows, skipped = [], {}
    for call in loaded["rows"]:
        entry = data.get(call["symbol"])
        if entry is None:
            skipped[call["symbol"]] = "kein Kursverlauf"
            continue
        measured = evaluate_call(call, entry[0], market_bars)
        if measured is None:
            skipped[call["symbol"]] = "kein auflösbares Handelsfenster"
            continue
        rows.append(measured)
    rows.sort(key=lambda row: (row["entry"], row["symbol"]))
    if len(rows) < MIN_CALLS:
        return {"status": "insufficient_data", "mode": "PAPER_ONLY",
                "reason": f"Nur {len(rows)} auswertbare Calls; {MIN_CALLS} nötig.",
                "source": loaded["source"], "observations": len(rows),
                "skipped": skipped, "freshness": loaded.get("freshness"),
                "data_fresh": fresh, "promotion_allowed": False,
                "gates": {"data_present": True, "data_fresh": fresh,
                          "tone_measured": False}}
    cut = max(1, int(len(rows) * (1 - HOLDOUT_SHARE)))
    selection, holdout = rows[:cut], rows[cut:]
    high = [row for row in rows if row["signal"] == "high_tone"]
    low = [row for row in rows if row["signal"] == "low_tone"]
    high_holdout = [row for row in holdout if row["signal"] == "high_tone"]
    low_holdout = [row for row in holdout if row["signal"] == "low_tone"]
    high_metrics, low_metrics = _metrics(high), _metrics(low)
    stable = bool(high_metrics and low_metrics and high_holdout and low_holdout
                  and high_metrics["mean_excess_pct"] > low_metrics["mean_excess_pct"]
                  and fmean(row["excess_pct"] for row in high_holdout)
                  > fmean(row["excess_pct"] for row in low_holdout))
    stable = bool(stable and fresh)
    return {
        "status": "ok", "mode": "PAPER_ONLY", "source": loaded["source"],
        "observations": len(rows), "symbols": sorted({row["symbol"] for row in rows}),
        "skipped": skipped, "selection_calls": len(selection),
        "holdout_calls": len(holdout), "high": high_metrics, "low": low_metrics,
        "high_holdout": _metrics(high_holdout), "low_holdout": _metrics(low_holdout),
        "freshness": loaded.get("freshness"), "data_fresh": fresh,
        "candidate": stable, "promotion_allowed": False,
        "gates": {"data_present": True, "data_fresh": fresh, "tone_measured": True},
        "rows": rows,
        "note": ("Transparentes Lexikon plus explizite Guidance-Phrasen; kein "
                 "FinBERT, keine Stimmung aus einer späteren Quelle. Der "
                 "Forward-Return beginnt am nächsten Open nach available_at."),
    }
