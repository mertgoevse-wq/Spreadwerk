"""Replay public daily history one market at a time for LightGBM."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from http.client import HTTPException
import json
import re
from time import monotonic, sleep
from urllib.parse import urlencode

from mass_data import MarketPlan, discover_plans, fetch_market
from model_data import (MIN_CONTIGUOUS_BARS, _fetch_bytes, _parse_venue_rows, _validated_daily_bars,
                        contiguous_daily_bars, fingerprint)

ARCHIVE_VENUES = ("Binance", "Bitvavo", "Bitstamp", "Coinbase")
KRAKEN = "https://api.kraken.com/0/public"
KRAKEN_DOCS = "https://docs.kraken.com/api-reference/market-data/get-ohlc-data"
KRAKEN_SOURCE = "kraken_recent_1d_api"
_last_kraken_fetch = 0.0


def _kraken_request(path):
    global _last_kraken_fetch
    sleep(max(0.0, 1.0 - (monotonic() - _last_kraken_fetch)))
    _last_kraken_fetch = monotonic()
    payload = json.loads(_fetch_bytes(f"{KRAKEN}/{path}", max_bytes=3_145_728))
    if not isinstance(payload, dict) or payload.get("error") or not isinstance(payload.get("result"), dict):
        raise ValueError("Kraken-Quelle momentan nicht verfügbar.")
    return payload


def _kraken_plans(symbols):
    coverage = dict(status="unavailable", source=KRAKEN_DOCS, maximum_reply_rows=720)
    try:
        payload = _kraken_request("AssetPairs")
    except (OSError, HTTPException, ValueError):
        return [], coverage
    now = datetime.now(UTC)
    end = now.date()
    selected = {symbol.upper() for symbol in symbols} if symbols else None
    plans = {}
    for key, metadata in sorted(payload["result"].items()):
        if not isinstance(metadata, dict) or metadata.get("status") != "online":
            continue
        base, slash, quote = str(metadata.get("wsname", "")).partition("/")
        base = {"XBT": "BTC", "XDG": "DOGE"}.get(base, base)
        if not slash or quote != "EUR" or not re.fullmatch(r"[A-Z0-9]{1,30}", base):
            continue
        symbol = base + "EUR"
        if selected is not None and symbol not in selected:
            continue
        try:
            least_base = Decimal(str(metadata["ordermin"]))
            least_eur = Decimal(str(metadata["costmin"]))
            decimals = metadata["lot_decimals"]
            if type(decimals) is not int or not 0 <= decimals <= 18 or not all(
                value.is_finite() and value > 0 for value in (least_base, least_eur)
            ):
                continue
        except (KeyError, InvalidOperation):
            continue
        rules = {"min_base": str(least_base), "min_quote": str(least_eur), "step": str(Decimal(1).scaleb(-decimals))}
        plans.setdefault(symbol, MarketPlan("Kraken", symbol, end - timedelta(days=720), end, rules,
                                           KRAKEN_SOURCE, "online", metadata_observed_at=now.isoformat(), pair=key))
    return list(plans.values()), {**coverage, "status": "recent_history", "planned_markets": len(plans)}


def training_plan(symbols=None):
    discovery = discover_plans(venues=ARCHIVE_VENUES, include_historical=True, symbols=symbols)
    eligible = [plan for plan in discovery.plans if plan.rules is not None]
    coverage = dict(discovery.coverage)
    # A transient metadata failure can otherwise remove an entire exchange
    # from a multi-hour run. Retry only those sources before committing to the plan.
    unavailable = [venue for venue in ARCHIVE_VENUES
                   if (coverage.get(venue) or {}).get("status") == "unavailable"]
    if unavailable:
        retry = discover_plans(venues=unavailable, include_historical=True, symbols=symbols)
        eligible.extend(plan for plan in retry.plans if plan.rules is not None)
        coverage.update(retry.coverage)
    kraken, kraken_coverage = _kraken_plans(symbols)
    if kraken_coverage["status"] == "unavailable":
        kraken, kraken_coverage = _kraken_plans(symbols)
    eligible.extend(kraken)
    eligible.sort(key=lambda plan: (plan.symbol != "BTCEUR", plan.venue, plan.symbol))
    return eligible, {**coverage, "Kraken": kraken_coverage}


def _kraken_market(plan):
    errors = 0
    try:
        query = urlencode({"pair": plan.pair, "interval": 1440})
        payload = _kraken_request(f"OHLC?{query}")
        first, last = (int(datetime.combine(day, datetime.min.time(), UTC).timestamp()) for day in (plan.start, plan.end))
        bars = [bar for bar in _validated_daily_bars(_parse_venue_rows("kraken", payload), first, last)
                if bar.volume > 0 and bar.start % 86_400 == 0]
    except (OSError, HTTPException, ValueError, KeyError, TypeError, OverflowError):
        bars = []
        errors = 1

    def date_at(timestamp):
        return datetime.fromtimestamp(timestamp, UTC).date().isoformat()

    used = contiguous_daily_bars(bars)
    return used if len(used) >= MIN_CONTIGUOUS_BARS else (), plan.rules, dict(
        venue="Kraken", symbol=plan.symbol, source=KRAKEN_SOURCE, status="recent_history" if bars else "unavailable",
        rules_as_of=plan.metadata_observed_at, data_sha256=fingerprint(bars) if bars else None,
        observed_start=date_at(bars[0].start) if bars else None, observed_end=date_at(bars[-1].end) if bars else None,
        missing_inside_observed_days=(bars[-1].end - bars[0].start) // 86400 - len(bars) if bars else None,
        bars_read=len(bars), bars_used=len(used), errors=errors,
    )


def training_market(plan):
    if plan.source == KRAKEN_SOURCE:
        return _kraken_market(plan)
    source = fetch_market(plan)
    bars = contiguous_daily_bars(source.bars)
    provenance = source.provenance
    summary = {key: provenance.get(key) for key in (
        "venue", "symbol", "source", "status", "rules_as_of", "data_sha256", "observed_start",
        "observed_end", "missing_inside_observed_days",
    )}
    summary.update(bars_read=len(source.bars), bars_used=len(bars), errors=len(provenance.get("archive_errors", ())))
    return bars if len(bars) >= MIN_CONTIGUOUS_BARS else (), {key: str(value) for key, value in source.rules.items()}, summary
