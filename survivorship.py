"""Point-in-time universe and the openly missing delisted titles.

A backtest over today's catalog silently excludes companies that went bankrupt
or were acquired.  That is survivorship bias, and it cannot be closed by
wishing for better data.  This module does two honest things instead:

* it keeps a registry of delisted titles with their first and last trade dates,
* it builds the universe that was actually listed on a given day and reports
  whether the registry is complete.

With an empty registry the report says ``survivorship_complete=false`` and names
the gap.  With imported titles the engine can include them for the period in
which they traded.  No entry is invented: the registry is data, not a default.

Registry format (``<data-dir>/global/delisted.json``, git-ignored)::

    {"as_of": "2026-11-21", "source": "...", "titles": [
      {"symbol": "TWTR", "name": "Twitter", "first_trade": "2013-11-07",
       "last_trade": "2022-10-27", "reason": "acquisition"}]}

A CSV with the columns ``symbol,name,first_trade,last_trade,reason`` can be
imported with :func:`import_csv`.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import UTC, date, datetime
from pathlib import Path

REGISTRY_NAME = "delisted.json"
REQUIRED = ("symbol", "first_trade", "last_trade")


def _day(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), UTC).date()
    text = str(value).strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def validate(payload) -> dict:
    """Return a cleaned registry plus a list of rejected rows."""
    if not isinstance(payload, dict):
        raise ValueError("Delisted-Register muss ein Objekt sein.")
    titles, rejected = [], []
    seen = set()
    for index, row in enumerate(payload.get("titles") or ()):
        if not isinstance(row, dict):
            rejected.append({"index": index, "reason": "kein Objekt"})
            continue
        missing = [key for key in REQUIRED if row.get(key) in (None, "")]
        symbol = str(row.get("symbol") or "").strip().upper()
        first, last = _day(row.get("first_trade")), _day(row.get("last_trade"))
        if missing or not symbol or first is None or last is None or last < first:
            rejected.append({"index": index, "symbol": symbol or None,
                             "reason": "Pflichtfeld fehlt oder Datum ungültig"})
            continue
        if symbol in seen:
            rejected.append({"index": index, "symbol": symbol, "reason": "Duplikat"})
            continue
        seen.add(symbol)
        titles.append({"symbol": symbol, "name": str(row.get("name") or symbol),
                       "first_trade": first.isoformat(), "last_trade": last.isoformat(),
                       "reason": str(row.get("reason") or "")})
    titles.sort(key=lambda item: (item["first_trade"], item["symbol"]))
    return {"as_of": str(payload.get("as_of") or ""),
            "source": str(payload.get("source") or "unbekannt"),
            "titles": titles, "rejected": rejected}


def load_registry(path) -> dict:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError:
        return {"as_of": "", "source": "", "titles": [], "rejected": [],
                "path": str(path), "exists": False}
    except ValueError as exc:
        return {"as_of": "", "source": "", "titles": [], "rejected": [],
                "path": str(path), "exists": True, "error": str(exc)[:160]}
    cleaned = validate(payload)
    cleaned.update(path=str(path), exists=True)
    return cleaned


def import_csv(text: str, *, source: str = "csv") -> dict:
    """Parse a delisted-title CSV into the registry format."""
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        rows.append({key: (row.get(key) or "").strip() for key in
                     ("symbol", "name", "first_trade", "last_trade", "reason")})
    return validate({"as_of": datetime.now(UTC).date().isoformat(),
                     "source": source, "titles": rows})


def listed_on(title, day) -> bool:
    """Was the title listed on ``day``?  A missing date means unknown."""
    moment = _day(day)
    first, last = _day(title.get("first_trade")), _day(title.get("last_trade"))
    if moment is None or first is None or last is None:
        return False
    return first <= moment <= last


def point_in_time(series: dict, registry: dict, day) -> dict:
    """Symbols with a bar on ``day`` plus delisted titles listed but missing.

    ``series`` maps symbol to a bar sequence.  A registered title outside the
    current catalog has no bars; it is returned under ``missing_bars`` instead
    of being silently dropped.
    """
    moment = _day(day)
    if moment is None:
        raise ValueError("Ungültiger Stichtag.")
    prices = {}
    for symbol, bars in series.items():
        if not bars:
            continue
        for bar in bars:
            if datetime.fromtimestamp(bar.start, UTC).date() == moment:
                prices[symbol] = bar.close
                break
    registered = {item["symbol"] for item in registry.get("titles", ())}
    missing = [item["symbol"] for item in registry.get("titles", ())
               if listed_on(item, moment) and item["symbol"] not in prices]
    return {"as_of": moment.isoformat(), "prices": prices,
            "registered_delisted": sorted(registered),
            "missing_bars": sorted(missing),
            "complete": not missing}


def coverage(catalog_symbols, registry: dict) -> dict:
    """Describe how much of the historical universe the registry covers."""
    catalog = {str(symbol).upper() for symbol in catalog_symbols}
    titles = registry.get("titles") or ()
    known = {item["symbol"] for item in titles}
    return {
        "catalog": len(catalog),
        "delisted_registered": len(titles),
        "overlap_with_catalog": len(catalog & known),
        "survivorship_complete": False,  # never true without a full vendor feed
        "source": registry.get("source") or "",
        "registry_exists": bool(registry.get("exists")),
        "rejected_rows": len(registry.get("rejected") or ()),
        "delisted_titles": sorted(known),
        "note": ("Das Register verringert den Long-Bias nur für die tatsächlich "
                 "eingetragenen Titel. Ohne vollständige Delisting-Quelle bleibt "
                 "das Universum survivorship-verzerrt."),
    }


def audit_series(series: dict, registry: dict, *, minimum_bars=250) -> dict:
    """Check catalog coverage and name titles that cannot be backtested."""
    rows, missing = [], []
    for symbol, bars in sorted(series.items()):
        if not bars or len(bars) < minimum_bars:
            continue
        first = datetime.fromtimestamp(bars[0].start, UTC).date()
        last = datetime.fromtimestamp(bars[-1].start, UTC).date()
        rows.append({"symbol": symbol, "first_bar": first.isoformat(),
                     "last_bar": last.isoformat(), "bars": len(bars)})
    for item in registry.get("titles", ()):
        stem = item["symbol"]
        if stem not in series:
            missing.append({"symbol": stem, "name": item["name"],
                            "first_trade": item["first_trade"],
                            "last_trade": item["last_trade"],
                            "reason": item["reason"]})
    block = coverage(series, registry)
    block.update({"priced_titles": len(rows), "missing_bars": missing,
                  "long_bias_warning": ("Aktien- und Indexreihen beginnen mit den "
                                        "Überlebenden des heutigen Katalogs.")})
    return block
