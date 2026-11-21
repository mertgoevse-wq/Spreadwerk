"""Calibrate the execution cost model against observed quotes or fills.

The static spread table in :mod:`execution_reality` is a written-down assumption.
This module replaces it with a measured half-spread when data exists:

* **quotes**: rows with ``bid`` and ``ask`` produce the quoted half-spread,
* **fills**: rows with ``price``, ``mid`` and ``side`` produce the signed
  effective half-spread actually paid.

Both paths are median-based, so one crossed quote cannot set the model.  A
calibration is stored as ``<data-dir>/backtests/cost-calibration.json`` with its
source, sample count and timestamp.  Without input the report says
``uncalibrated`` and the static table stays active; nothing is guessed.

The calibration changes a *research* cost assumption only.  It cannot place an
order and it never raises a strategy's qualification by itself.
"""
from __future__ import annotations

import json
import math
import ssl
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from time import sleep
from urllib.parse import quote
from urllib.request import Request, urlopen

CALIBRATION_NAME = "cost-calibration.json"
MIN_SAMPLES = 20
MIN_BPS = 0.5
MAX_BPS = 100.0


def _positive(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)) and float(value) > 0)


def half_spread_bps(bid, ask):
    """Quoted half-spread in basis points, or ``None`` for an invalid quote."""
    if not (_positive(bid) and _positive(ask)) or ask < bid:
        return None
    mid = (float(bid) + float(ask)) / 2
    return (float(ask) - float(bid)) / 2 / mid * 10_000


def effective_half_spread_bps(price, mid, side):
    """Signed cost of a fill relative to the mid, in basis points."""
    if not (_positive(price) and _positive(mid)):
        return None
    side = str(side).upper()
    if side not in {"BUY", "SELL"}:
        return None
    cost = (float(price) - float(mid)) / float(mid) * 10_000
    return cost if side == "BUY" else -cost


def _clamp(value):
    return round(max(MIN_BPS, min(MAX_BPS, float(value))), 4)


def calibrate_quotes(rows, *, min_samples=MIN_SAMPLES):
    """Per-category medians from quote rows ``{category, bid, ask}``."""
    per_category, per_symbol = {}, {}
    for row in rows:
        spread = half_spread_bps(row.get("bid"), row.get("ask"))
        if spread is None:
            continue
        category = str(row.get("category") or "?")
        symbol = str(row.get("symbol") or "?")
        per_symbol.setdefault(symbol, []).append(spread)
        per_category.setdefault(category, []).append(spread)
    symbols = {symbol: _clamp(median(values)) for symbol, values in per_symbol.items()
               if len(values) >= min_samples}
    categories = {category: _clamp(median(values))
                  for category, values in per_category.items()
                  if len(values) >= min_samples}
    return {"spreads_bps": categories, "symbols_bps": symbols,
            "quotes": sum(len(values) for values in per_category.values()),
            "symbols": len(symbols), "categories": len(categories),
            "method": "median quoted half-spread"}


def calibrate_fills(rows, *, min_samples=MIN_SAMPLES):
    """Per-category medians from fills ``{category, price, mid, side}``."""
    per_category, per_symbol = {}, {}
    for row in rows:
        spread = effective_half_spread_bps(row.get("price"), row.get("mid"), row.get("side"))
        if spread is None or spread < 0:
            # A price better than the mid is not a cost; keeping it would make
            # the model cheaper than the venue allows.
            continue
        category = str(row.get("category") or "?")
        symbol = str(row.get("symbol") or "?")
        per_symbol.setdefault(symbol, []).append(spread)
        per_category.setdefault(category, []).append(spread)
    symbols = {symbol: _clamp(median(values)) for symbol, values in per_symbol.items()
               if len(values) >= min_samples}
    categories = {category: _clamp(median(values))
                  for category, values in per_category.items()
                  if len(values) >= min_samples}
    return {"spreads_bps": categories, "symbols_bps": symbols,
            "fills": sum(len(values) for values in per_category.values()),
            "symbols": len(symbols), "categories": len(categories),
            "method": "median effective half-spread"}


BINANCE_BOOK = "https://api.binance.com/api/v3/ticker/bookTicker?symbol={symbol}"
BINANCE_SYMBOLS = ("BTCEUR", "ETHEUR", "SOLEUR", "XRPEUR",
                   "LINKEUR", "ADAEUR", "DOGEEUR", "AVAXEUR")


def _ssl_context():
    try:
        import certifi  # type: ignore
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # pragma: no cover
        return ssl.create_default_context()


def fetch_binance_book(symbol, *, timeout=15.0):
    request = Request(BINANCE_BOOK.format(symbol=quote(symbol, safe="")),
                      headers={"User-Agent": "Spreadwerk/3 research",
                               "Accept": "application/json"})
    with urlopen(request, timeout=timeout, context=_ssl_context()) as response:
        return json.loads(response.read(64 * 1024))


def calibrate_binance(symbols=BINANCE_SYMBOLS, *, fetcher=None, samples=3,
                      pause=0.6):
    """Measure the quoted crypto half-spread from the public EUR book.

    One snapshot is an anecdote; the median over several snapshots and symbols
    is a defensible order-of-magnitude calibration.  Maker/taker fees are not
    part of the spread and stay in the separate 10 bp fee term.
    """
    fetcher = fetcher or fetch_binance_book
    rows = []
    for round_ in range(max(1, int(samples))):
        for symbol in symbols:
            payload = fetcher(symbol)
            try:
                bid, ask = float(payload["bidPrice"]), float(payload["askPrice"])
            except (KeyError, TypeError, ValueError):
                continue
            rows.append({"symbol": symbol, "category": "Krypto", "bid": bid, "ask": ask})
        if pause and round_ + 1 < samples:
            sleep(pause)
    result = calibrate_quotes(rows, min_samples=max(3, len(symbols)))
    result["method"] = "median quoted half-spread, Binance EUR bookTicker"
    result["symbols_sampled"] = sorted({row["symbol"] for row in rows})
    return result


def save_calibration(data_dir, calibration, *, source):
    if not isinstance(calibration, dict) or not calibration.get("spreads_bps"):
        raise ValueError("Kalibrierung ohne Kategorien.")
    directory = Path(data_dir) / "backtests"
    directory.mkdir(parents=True, exist_ok=True)
    payload = {"generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
               "source": source, "min_samples": MIN_SAMPLES,
               "spreads_bps": calibration["spreads_bps"],
               "symbols_bps": calibration.get("symbols_bps", {}),
               "samples": calibration.get("quotes", calibration.get("fills", 0)),
               "method": calibration.get("method")}
    target = directory / CALIBRATION_NAME
    pending = target.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(target)
    return target


def load_calibration(data_dir):
    """Read a saved calibration; a missing or broken file is not an error."""
    path = Path(data_dir) / "backtests" / CALIBRATION_NAME
    try:
        mtime = path.stat().st_mtime
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    spreads = payload.get("spreads_bps") if isinstance(payload, dict) else None
    if not isinstance(spreads, dict) or not spreads:
        return None
    cleaned = {str(key): _clamp(value) for key, value in spreads.items()
               if _positive(value)}
    if not cleaned:
        return None
    return {"spreads_bps": cleaned,
            "symbols_bps": {str(key): _clamp(value)
                            for key, value in (payload.get("symbols_bps") or {}).items()
                            if _positive(value)},
            "source": str(payload.get("source") or "saved calibration"),
            "generated_at": payload.get("generated_at"), "path": str(path),
            "age_seconds": max(0.0, datetime.now(UTC).timestamp() - mtime)}


def apply_to_execution(data_dir, *, reality=None):
    """Activate a saved calibration in :mod:`execution_reality`.

    ``reality`` lets a ``__main__`` caller pass its own module object instead
    of importing a second copy of the same file.
    """
    if reality is None:
        import execution_reality as reality

    calibration = load_calibration(data_dir)
    if calibration is None:
        reality.reset_spread_model()
        return {"active": False, "source": "static_model",
                "spreads_bps": dict(reality.SPREAD_BPS)}
    reality.use_spread_model(calibration["spreads_bps"], calibration["source"])
    return {"active": True, **{key: calibration[key] for key in
                               ("source", "generated_at", "path")},
            "spreads_bps": dict(calibration["spreads_bps"])}


def report(data_dir):
    calibration = load_calibration(data_dir)
    if calibration is None:
        return {"status": "uncalibrated",
                "reason": ("Keine gemessenen Quotes oder Fills unter "
                           "data/backtests/cost-calibration.json. Die statische "
                           "Spreadannahme bleibt aktiv."),
                "example": {"quotes": [{"symbol": "NVDA", "category": "Aktien USA",
                                        "bid": 100.0, "ask": 100.02}]}}
    return {"status": "calibrated", **calibration,
            "note": "Gemessener Halbs-Spread je Kategorie; Impact bleibt ein Modell."}
