"""ECB euro reference rates as a documented, causal FX source.

The European Central Bank publishes one reference rate per TARGET business day
at about 16:00 CET.  For a daily bar dated ``D`` this module never uses the rate
published on ``D``: it uses the latest rate whose date is strictly earlier,
because that is the rate a euro investor could have known before the bar.  A
rate older than four calendar days is treated as missing instead of being
carried forward.

The rates are reference fixings, not tradable OHLC quotes.  They are therefore
used only for EUR conversion and calendar evidence, never as a substitute for a
strategy's price bars.

The CSV is cached under ``<data-dir>/global/ecb-fx.json`` (git-ignored).  No key
is needed and nothing here can place an order.
"""
from __future__ import annotations

import csv
import io
import json
import ssl
from bisect import bisect_left
from datetime import UTC, date, datetime
from pathlib import Path
from time import time
from urllib.request import Request, urlopen

from cache_freshness import inspect_cache

API = ("https://data-api.ecb.europa.eu/service/data/EXR/"
       "D.USD+JPY+GBP+CHF+CNY.EUR.SP00.A?format=csvdata")
CURRENCIES = ("USD", "JPY", "GBP", "CHF", "CNY")
USER_AGENT = "Spreadwerk/3 paper research (no orders)"
CACHE_NAME = "ecb-fx.json"
MAX_BYTES = 8 * 1024 * 1024
# TARGET closes on Good Friday, Easter Monday, Christmas and the following
# weekday; the longest observed fixing gap is five calendar days.  Yahoo series
# are held to four days, because their five-to-eight-day holes are data gaps,
# not holidays.
DEFAULT_TTL = 12 * 3600
MAX_AGE_DAYS = 5


class EcbFxError(ValueError):
    """The ECB series could not be read or validated."""


def _ssl_context():
    """Use certifi when the system store is incomplete (common on Windows)."""
    try:
        import certifi  # type: ignore
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # pragma: no cover - depends on the local Python install
        return ssl.create_default_context()


def fetch_csv(*, timeout: float = 30.0) -> str:
    request = Request(API, headers={"User-Agent": USER_AGENT, "Accept": "text/csv"})
    with urlopen(request, timeout=timeout, context=_ssl_context()) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise EcbFxError("ECB-Antwort zu groß.")
    return raw.decode("utf-8-sig")


def parse_csv(text: str) -> dict[str, dict[str, float]]:
    """Turn the ECB ``csvdata`` response into ``{currency: {date: rate}}``."""
    if not isinstance(text, str) or "TIME_PERIOD" not in text:
        raise EcbFxError("Antwort enthält keine ECB-Zeitspalte.")
    rates: dict[str, dict[str, float]] = {}
    for row in csv.DictReader(io.StringIO(text)):
        currency = (row.get("CURRENCY") or "").strip().upper()
        day = (row.get("TIME_PERIOD") or "").strip()
        if currency not in CURRENCIES or len(day) != 10:
            continue
        try:
            value = float(row.get("OBS_VALUE") or "")
        except (TypeError, ValueError):
            continue
        if value <= 0:
            continue
        try:
            datetime.strptime(day, "%Y-%m-%d")
        except ValueError:
            continue
        rates.setdefault(currency, {})[day] = value
    if not rates:
        raise EcbFxError("Keine gültigen ECB-Referenzkurse in der Antwort.")
    return {currency: dict(sorted(values.items())) for currency, values in rates.items()}


class EcbFx:
    """Cached ECB reference rates with a strictly-before lookup rule."""

    def __init__(self, data_dir, *, fetcher=None, clock=time, ttl=DEFAULT_TTL):
        self.directory = Path(data_dir) / "global"
        self.path = self.directory / CACHE_NAME
        self.fetcher = fetcher or fetch_csv
        self.clock = clock
        self.ttl = float(ttl)
        self._state = None
        self._mtime = 0.0

    # -- cache ---------------------------------------------------------
    def _read(self):
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get("rates"), dict):
            return None
        return payload

    def load(self):
        """Read once per file modification; a broken cache is not trusted."""
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            return None
        if self._state is not None and mtime == self._mtime:
            return self._state
        payload = self._read()
        if payload is None:
            return None
        cleaned = {}
        for currency, values in payload["rates"].items():
            if currency not in CURRENCIES or not isinstance(values, dict):
                continue
            cleaned[currency] = {str(day): float(rate) for day, rate in values.items()
                                 if isinstance(rate, (int, float)) and float(rate) > 0}
        self._state = {"fetched_at": payload.get("fetched_at"),
                       "source": payload.get("source", "ecb-exr"),
                       "rates": cleaned}
        self._mtime = mtime
        return self._state

    def refresh(self, *, force=False):
        payload = self.load()
        freshness = inspect_cache(self.path, max_age_seconds=self.ttl,
                                  expected_source="ecb-exr", now=self.clock())
        # File mtime is not evidence: copying or touching an old CSV must not
        # reset its freshness.  Only the embedded fetch timestamp counts.
        if payload and not force and freshness["fresh"]:
            return self.status()
        try:
            text = self.fetcher()
            rates = parse_csv(text)
        except (OSError, ValueError, TypeError) as exc:
            return {"state": "failed", "error": str(exc)[:160],
                    "cached": bool(payload), "source": "ecb-exr",
                    "freshness": freshness}
        self.directory.mkdir(parents=True, exist_ok=True)
        document = {"source": "ecb-exr", "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "url": API, "rates": rates}
        pending = self.path.with_suffix(".tmp")
        pending.write_text(json.dumps(document, separators=(",", ":")), encoding="utf-8")
        pending.replace(self.path)
        self._state = None
        self._mtime = 0.0
        return self.status()

    def status(self):
        payload = self.load()
        if not payload:
            return {"state": "unavailable", "currencies": [], "source": "ecb-exr",
                    "message": "Kein ECB-Cache vorhanden."}
        freshness = inspect_cache(self.path, max_age_seconds=self.ttl,
                                  expected_source="ecb-exr", now=self.clock())
        rows = []
        for currency, values in payload["rates"].items():
            days = sorted(values)
            gaps = [(date.fromisoformat(days[index]) - date.fromisoformat(days[index - 1])).days
                    for index in range(1, len(days))]
            rows.append({"currency": currency, "days": len(values),
                         "from": days[0] if days else None,
                         "until": days[-1] if days else None,
                         "max_gap_days": max(gaps) if gaps else None,
                         "gaps_over_4_days": sum(1 for gap in gaps if gap > 4)})
        latest = max((row["until"] for row in rows if row["until"]), default=None)
        latest_age = None
        if latest:
            latest_age = (datetime.fromtimestamp(self.clock(), UTC).date()
                          - date.fromisoformat(latest)).days
        fresh = bool(freshness["fresh"])
        return {"state": "ready" if fresh else "stale", "source": "ecb-exr",
                "fetched_at": payload.get("fetched_at"),
                "fresh": fresh, "stale": not fresh,
                "age_seconds": freshness["age_seconds"],
                "max_age_seconds": int(self.ttl),
                "freshness": freshness,
                "latest_rate": latest, "latest_rate_age_days": latest_age,
                "currencies": sorted(payload["rates"]),
                "coverage": sorted(rows, key=lambda row: row["currency"]),
                "reference_calendar_clean": all((row["max_gap_days"] or 0) <= MAX_AGE_DAYS
                                                for row in rows),
                "note": "Referenzkurse, keine handelbaren OHLC-Kurse."}

    # -- lookup --------------------------------------------------------
    def rate_before(self, currency: str, stamp: int, *, max_age_days: int = MAX_AGE_DAYS):
        """Latest rate strictly before ``stamp``; ``None`` if missing or stale.

        The returned tuple is ``(rate, iso_date, age_days)``.
        """
        payload = self.load()
        if not payload:
            return None
        series = payload["rates"].get(str(currency).upper())
        if not series:
            return None
        days = list(series)
        try:
            moment = datetime.fromtimestamp(int(stamp), UTC).date()
        except (OverflowError, OSError, ValueError):
            return None
        index = bisect_left(days, moment.isoformat()) - 1
        if index < 0:
            return None
        day = days[index]
        age = (moment - date.fromisoformat(day)).days
        if age < 0 or age > int(max_age_days):
            return None
        return series[day], day, age


def load_ecb(data_dir) -> EcbFx:
    """Return a cached reader; it performs no network call by itself."""
    return EcbFx(data_dir)
