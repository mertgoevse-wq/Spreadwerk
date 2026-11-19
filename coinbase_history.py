"""Read the Coinbase Exchange's public native EUR spot daily history."""

from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from threading import Lock
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
import json

from market import RULE_KEYS, _coinbase_catalog, _number
from model_data import DAY
from model_features import Bar


PRODUCTS = "https://api.exchange.coinbase.com/products"
SOURCE = "coinbase_exchange_spot_1d_api"
CANDLES_DOCS = "https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles"
PRODUCTS_DOCS = "https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-all-known-trading-pairs"
TRADING_RULES = "https://www.coinbase.com/legal/trading_rules"
MARKETS = "https://exchange.coinbase.com/markets"
LAUNCH = "https://www.coinbase.com/blog/coinbase-launches-first-regulated-bitcoin-exchange-in-the-u-s"
_FLOOR = date(2015, 1, 26)
_WINDOW_DAYS = 299
_LOCK = Lock()
_next_request = 0.0
_paused_until = 0.0


def _pace(cancel):
    from mass_data import _cancelled

    global _next_request
    with _LOCK:
        now = monotonic()
        if now < _paused_until:
            raise ValueError("coinbase_rate_limited")
        scheduled = max(now, _next_request)
        # Archive traffic uses at most half of the 10 requests/s public allowance.
        _next_request = scheduled + 0.2
    sleep(max(0, scheduled - monotonic()))
    _cancelled(cancel)
    with _LOCK:
        if monotonic() < _paused_until:
            raise ValueError("coinbase_rate_limited")


def _pause(error):
    global _paused_until
    try:
        delay = int(error.headers.get("Retry-After", "60"))
    except (AttributeError, TypeError, ValueError):
        delay = 60
    with _LOCK:
        _paused_until = max(_paused_until, monotonic() + min(900, max(1, delay)))


def discover(selected, today, fetch, cancel, *, include_historical=False):
    """Create one plan per known native EUR product, with observed current rules."""
    from mass_data import MarketPlan, _SOURCE_ERRORS, _SYMBOL, _cancelled, _source_error

    _cancelled(cancel)
    info = {
        "status": "unavailable", "metadata_source": PRODUCTS,
        "market_documentation": PRODUCTS_DOCS, "candles_documentation": CANDLES_DOCS,
        "request_floor": _FLOOR.isoformat(), "request_floor_source": LAUNCH,
        "delisted_discovery": "known_products_only", "include_historical": include_historical,
        "rules_documentation": [TRADING_RULES, MARKETS],
        "rule_min_base_fallback": "smallest positive base_increment when base_min_size is absent",
    }
    try:
        _pace(cancel)
        raw = fetch(PRODUCTS, max_bytes=2 * 1024 * 1024)
        entries = json.loads(raw)
        if not isinstance(entries, list):
            raise ValueError("invalid_market_metadata")
    except _SOURCE_ERRORS as exc:
        if isinstance(exc, HTTPError) and exc.code == 429:
            _pause(exc)
        info["metadata_error"] = _source_error(exc)
        return (), info

    checksum = sha256(raw).hexdigest()
    observed_at = datetime.now(UTC).isoformat()
    instruments = {symbol + "EUR": row for symbol, row in _coinbase_catalog(entries).items()
                   if _SYMBOL.fullmatch(symbol + "EUR")}
    plans = []
    for symbol, row in sorted(instruments.items()):
        if ((selected is not None and symbol not in selected) or today <= _FLOOR
                or (row["status"] != "online" and not include_historical)):
            continue
        rules = {field: row[field] for field in RULE_KEYS} if row["eligible"] else None
        plans.append(MarketPlan("Coinbase", symbol, _FLOOR, today, rules, SOURCE, row["status"],
                                metadata_sha256=checksum, metadata_observed_at=observed_at, pair=row["pair"]))

    active = sum(row["status"] == "online" for row in instruments.values())
    info.update(status="historical_api_available", discovered_active=active,
                discovered_inactive=len(instruments) - active, planned_markets=len(plans),
                metadata_sha256=checksum, metadata_observed_at=observed_at,
                unknown_requested_symbols=sorted(selected - instruments.keys()) if selected else [])
    _cancelled(cancel)
    return tuple(plans), info


def fetch_bars(plan, first, last, fetch, cancel):
    """Request explicit closed daily windows and preserve sparse coverage."""
    from mass_data import _SOURCE_ERRORS, _cancelled, _source_error, _timestamp

    bars, errors, responses = {}, [], []
    _cancelled(cancel)
    last = min(last, datetime.now(UTC).date())
    window_start = first
    while window_start < last:
        _cancelled(cancel)
        window_end = min(last, window_start + timedelta(days=_WINDOW_DAYS))
        lower, upper = _timestamp(window_start), _timestamp(window_end)
        query = urlencode({"granularity": DAY, "start": f"{window_start}T00:00:00Z",
                           "end": f"{window_end}T00:00:00Z"})
        url = f"{PRODUCTS}/{plan.pair}/candles?{query}"
        window_start = window_end
        try:
            _pace(cancel)
            raw = fetch(url, max_bytes=512 * 1024)
            rows = json.loads(raw)
            if not isinstance(rows, list) or len(rows) > 300:
                raise ValueError("invalid_candle_response")
        except _SOURCE_ERRORS as exc:
            if isinstance(exc, HTTPError) and exc.code == 429:
                _pause(exc)
            label = _source_error(exc)
            errors.append({"url": url, "error": label})
            if label in ("HTTP 401", "HTTP 403", "HTTP 404", "HTTP 429", "coinbase_rate_limited"):
                break
            continue

        rejected, outside = 0, 0
        for row in rows:
            try:
                if not isinstance(row, list) or len(row) != 6 or type(row[0]) is not int:
                    raise ValueError("invalid_candle_fields")
                timestamp, low, high, opening, close, volume = row
                if not lower <= timestamp < upper:
                    outside += 1
                    continue
                if timestamp % DAY or timestamp in bars:
                    raise ValueError("invalid_candle_time")
                bar = Bar(timestamp, timestamp + DAY, *map(_number, (opening, high, low, close, volume)))
                if bar.volume == 0:
                    raise ValueError("zero_volume")
                bars[timestamp] = bar
            except (TypeError, ValueError, OverflowError):
                rejected += 1
        responses.append({"url": url, "sha256": sha256(raw).hexdigest(), "rejected_rows": rejected,
                          "out_of_window_rows": outside})
    _cancelled(cancel)
    return bars, errors, {
        "archive_documentation": CANDLES_DOCS, "metadata_source": PRODUCTS,
        "archive_index_start": None, "archive_index_end": None,
        "verified_archives": [], "api_responses": responses,
    }
