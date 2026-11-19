"""Bounded, checksummed transfers of native EUR spot daily bars for research."""

from concurrent.futures import ThreadPoolExecutor
from csv import Error as CsvError, reader
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from http.client import HTTPException
from io import BytesIO, TextIOWrapper
import json
import re
from threading import Lock
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

import coinbase_history
from market import BITSTAMP_MARKETS, BITVAVO_MARKETS, VENUES, _bitstamp_catalog, _precision_step, _rules
from model_data import BINANCE, DAY, _extract_binance_rules, fingerprint
from model_features import Bar
from research_staging import ResearchCancelled, check_cancel


ARCHIVE = "https://data.binance.vision"
ARCHIVE_INDEX = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
ARCHIVE_DOCS = "https://github.com/binance/binance-public-data"
EXCHANGE_INFO = f"{BINANCE}/exchangeInfo?showPermissionSets=false&permissions=SPOT"
SOURCE = "binance_spot_1d_archive"
BITVAVO_SOURCE = "bitvavo_spot_1d_api"
BITVAVO_CANDLES = "https://api.bitvavo.com/v2/{pair}/candles"
BITVAVO_DOCS = "https://docs.bitvavo.com/docs/rest-api/get-candlestick-data/"
BITVAVO_MARKET_DOCS = "https://docs.bitvavo.com/docs/rest-api/get-markets/"
BITVAVO_LAUNCH = "https://bitvavo.com/en/about"
BITSTAMP_SOURCE = "bitstamp_spot_1d_api"
BITSTAMP_CANDLES = "https://www.bitstamp.net/api/v2/ohlc/{pair}/"
BITSTAMP_DOCS = "https://www.bitstamp.net/api/"
BITSTAMP_LAUNCH = "https://blog.bitstamp.net/post/bitstamps-fifth-anniversary/"
_BITSTAMP_FLOOR = date(2011, 1, 1)
_BITSTAMP_WINDOW = 1000
_BITVAVO_FLOOR = date(2018, 1, 1)
_BITVAVO_WINDOW = 1440
_BITVAVO_LOCK = Lock()
_bitvavo_next_request = 0.0
_bitvavo_paused_until = 0.0
_SYMBOL = re.compile(r"[A-Z0-9]{1,30}EUR")
_S3 = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
_DAY = timedelta(days=1)
_EPOCH = date(1970, 1, 1)
_MAX_LIST_PAGES = 32
_ZIP_LIMIT = 128 * 1024
_WORKERS = 6
_SOURCE_ERRORS = (OSError, HTTPException, ValueError, ElementTree.ParseError)


@dataclass(frozen=True)
class _ArchivePart:
    key: str
    start: date
    end: date


@dataclass(frozen=True)
class MarketPlan:
    venue: str
    symbol: str
    start: date
    end: date
    rules: dict | None
    source: str
    status: str
    monthly: tuple[_ArchivePart, ...] = field(default=(), repr=False)
    daily_tail: tuple[_ArchivePart, ...] = field(default=(), repr=False)
    metadata_sha256: str | None = None
    metadata_observed_at: str | None = None
    pair: str | None = None

    @property
    def key(self):
        return f"{self.venue}:{self.symbol}"


@dataclass(frozen=True)
class Discovery:
    plans: tuple[MarketPlan, ...]
    coverage: dict


@dataclass(frozen=True)
class MarketData:
    bars: tuple[Bar, ...]
    rules: dict | None
    provenance: dict


def _cancelled(cancel):
    if callable(cancel):
        if cancel():
            raise ResearchCancelled()
    else:
        check_cancel(cancel)


def _as_date(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return date.fromisoformat(value)


def _utc_day():
    return datetime.now(UTC).date()


def _next_month(day):
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1)


def _timestamp(day):
    return (day - _EPOCH).days * DAY


def _iso_day(seconds):
    return (_EPOCH + timedelta(days=seconds // DAY)).isoformat()


def _normalized_symbols(symbols):
    if symbols is None:
        return None
    if isinstance(symbols, str):
        symbols = (symbols,)
    selected = set()
    for raw in symbols:
        symbol = str(raw).strip().upper()
        if symbol.endswith(("-EUR", "/EUR")):
            symbol = symbol[:-4] + "EUR"
        elif not symbol.endswith("EUR"):
            symbol += "EUR"
        if not _SYMBOL.fullmatch(symbol):
            raise ValueError(f"Ungültiger EUR-Marktschlüssel: {raw}")
        selected.add(symbol)
    return selected


def _fetch_bytes(url, *, max_bytes):
    global _bitvavo_next_request, _bitvavo_paused_until
    bitvavo = url.startswith("https://api.bitvavo.com/")
    if bitvavo:
        with _BITVAVO_LOCK:
            now = monotonic()
            if now < _bitvavo_paused_until:
                raise ValueError("bitvavo_rate_limited")
            scheduled = max(now, _bitvavo_next_request)
            # Leave capacity for the local market feed on the same public limit.
            _bitvavo_next_request = scheduled + 0.2
        sleep(max(0, scheduled - monotonic()))
        with _BITVAVO_LOCK:
            if monotonic() < _bitvavo_paused_until:
                raise ValueError("bitvavo_rate_limited")
    request = Request(url, headers={"User-Agent": "Spreadwerk-Paper/1.0", "Accept-Encoding": "identity"})
    try:
        with urlopen(request, timeout=12) as response:
            raw = response.read(max_bytes + 1)
    except HTTPError as exc:
        if bitvavo and exc.code in (418, 429):
            with _BITVAVO_LOCK:
                _bitvavo_paused_until = monotonic() + 900
        raise
    if len(raw) > max_bytes:
        raise ValueError("response_too_large")
    return raw


def _source_error(exc):
    if isinstance(exc, HTTPError):
        exc.close()
        return f"HTTP {exc.code}"
    return str(exc) if type(exc) is ValueError else type(exc).__name__


def _parts(symbol, period, fetch, cancel, *, earliest=False, month=None, since=None):
    prefix = f"data/spot/{period}/klines/{symbol}/1d/{symbol}-1d-"
    query = {"list-type": 2, "prefix": prefix + (month.strftime("%Y-%m") if month else ""),
             "max-keys": 2 if earliest else 1000}
    if since is not None:
        query["start-after"] = prefix + since.isoformat()
    date_format = r"\d{4}-\d{2}" if period == "monthly" else r"\d{4}-\d{2}-\d{2}"
    key_pattern = re.compile(re.escape(prefix) + f"({date_format})\\.zip")
    parts = {}
    seen_tokens = set()
    for _ in range(_MAX_LIST_PAGES):
        _cancelled(cancel)
        url = f"{ARCHIVE_INDEX}?{urlencode(query)}"
        root = ElementTree.fromstring(fetch(url, max_bytes=1_048_576))
        if root.tag != f"{{{_S3['s3']}}}ListBucketResult":
            raise ValueError("invalid_archive_index")
        for item in root.findall("s3:Contents/s3:Key", _S3):
            key = item.text or ""
            match = key_pattern.fullmatch(key)
            if not match:
                continue
            code = match[1]
            first = date.fromisoformat(code + "-01" if period == "monthly" else code)
            last = _next_month(first) if period == "monthly" else first + _DAY
            parts[key] = _ArchivePart(key, first, last)
        if (earliest and parts) or root.findtext("s3:IsTruncated", namespaces=_S3) == "false":
            return tuple(sorted(parts.values(), key=lambda item: item.start))
        token = root.findtext("s3:NextContinuationToken", namespaces=_S3)
        if not token or token in seen_tokens:
            raise ValueError("invalid_archive_pagination")
        seen_tokens.add(token)
        query["continuation-token"] = token
    raise ValueError("archive_index_page_limit")


def _instrument_plan(symbol, instrument, *, today, fetch, cancel, metadata_sha, observed_at):
    monthly = tuple(part for part in _parts(symbol, "monthly", fetch, cancel) if part.start < today)
    earliest_daily = _parts(symbol, "daily", fetch, cancel, earliest=True)
    daily_tail = _parts(symbol, "daily", fetch, cancel,
                        since=monthly[-1].start if monthly else None)
    daily_tail = tuple(part for part in daily_tail if part.start < today)
    all_parts = (*monthly, *daily_tail, *(part for part in earliest_daily if part.start < today))
    if not all_parts:
        return None
    start = min(part.start for part in all_parts)
    end = min(today, max(part.end for part in all_parts))
    rules = None
    if instrument["status"] == "TRADING":
        try:
            rules = _extract_binance_rules(instrument)
        except (TypeError, ValueError, OverflowError):
            pass
    return MarketPlan("Binance", symbol, start, end, rules, SOURCE, instrument["status"],
                      monthly, daily_tail, metadata_sha, observed_at, symbol)


def _catalog_coverage(catalog):
    listed = {venue: set() for venue in VENUES}
    for row in catalog or ():
        if not isinstance(row, dict):
            continue
        venue, pair = row.get("venue"), row.get("pair")
        if venue in listed and isinstance(pair, str) and pair.upper().endswith("EUR"):
            listed[venue].add(pair)
    return {venue: {"status": "catalog_only" if markets else "no_catalog_observation",
                    "listed_markets": len(markets)} for venue, markets in listed.items()}


def _binance_plans(selected, include_historical, today, fetch, cancel):
    info = {"status": "unavailable", "metadata_source": EXCHANGE_INFO,
            "archives_documentation": ARCHIVE_DOCS, "archive_index": ARCHIVE_INDEX,
            "include_historical": include_historical}
    try:
        raw = fetch(EXCHANGE_INFO, max_bytes=16 * 1024 * 1024)
        payload = json.loads(raw)
        if not isinstance(payload, dict) or not isinstance(payload.get("symbols"), list):
            raise ValueError("invalid_exchange_metadata")
    except _SOURCE_ERRORS as exc:
        info["metadata_error"] = _source_error(exc)
        return (), info
    metadata_sha = sha256(raw).hexdigest()
    observed_at = datetime.now(UTC).isoformat()
    instruments = {}
    for instrument in payload["symbols"]:
        if not isinstance(instrument, dict):
            continue
        symbol, base = instrument.get("symbol"), instrument.get("baseAsset")
        status = instrument.get("status")
        if (isinstance(symbol, str) and _SYMBOL.fullmatch(symbol) and symbol == f"{base}EUR"
                and instrument.get("quoteAsset") == "EUR" and instrument.get("isSpotTradingAllowed") is True
                and isinstance(status, str) and status):
            instruments[symbol] = instrument
    eligible = {symbol: instrument for symbol, instrument in instruments.items()
                if (include_historical or instrument["status"] == "TRADING")
                and (selected is None or symbol in selected)}

    def plan(item):
        symbol, instrument = item
        try:
            return symbol, _instrument_plan(symbol, instrument, today=today, fetch=fetch, cancel=cancel,
                                            metadata_sha=metadata_sha, observed_at=observed_at), None
        except _SOURCE_ERRORS as exc:
            return symbol, None, _source_error(exc)

    plans, missing, errors = [], [], {}
    ordered = sorted(eligible.items(), key=lambda item: (item[1]["status"] != "TRADING", item[0]))
    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        for symbol, result, error in pool.map(plan, ordered):
            if error:
                errors[symbol] = error
            elif result is None:
                missing.append(symbol)
            else:
                plans.append(result)
    info.update(
        status="partial" if errors else "archive_indexed",
        metadata_sha256=metadata_sha, metadata_observed_at=observed_at,
        discovered_active=sum(item["status"] == "TRADING" for item in instruments.values()),
        discovered_inactive=sum(item["status"] != "TRADING" for item in instruments.values()),
        selected_markets=len(eligible), planned_markets=len(plans),
        without_archive=missing, index_errors=errors,
        unknown_requested_symbols=sorted(selected - instruments.keys()) if selected else [],
    )
    return tuple(plans), info


def _bitvavo_plans(selected, include_historical, today, fetch, cancel):
    _cancelled(cancel)
    info = {
        "status": "unavailable", "metadata_source": BITVAVO_MARKETS,
        "market_documentation": BITVAVO_MARKET_DOCS, "candles_documentation": BITVAVO_DOCS,
        "request_floor": _BITVAVO_FLOOR.isoformat(), "request_floor_source": BITVAVO_LAUNCH,
        "delisted_discovery": "unavailable",
    }
    try:
        raw = fetch(BITVAVO_MARKETS, max_bytes=2 * 1024 * 1024)
        entries = json.loads(raw)
        if not isinstance(entries, list):
            raise ValueError("invalid_market_metadata")
    except _SOURCE_ERRORS as exc:
        info["metadata_error"] = _source_error(exc)
        return (), info
    metadata_sha = sha256(raw).hexdigest()
    observed_at = datetime.now(UTC).isoformat()
    plans, instruments = {}, {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        base, pair, status = item.get("base"), item.get("market"), item.get("status")
        symbol = f"{base}EUR"
        if (item.get("quote") != "EUR" or not isinstance(base, str)
                or not _SYMBOL.fullmatch(symbol) or pair != f"{base}-EUR"
                or not isinstance(status, str) or not status):
            continue
        instruments[symbol] = status
        if ((selected is not None and symbol not in selected) or today <= _BITVAVO_FLOOR
                or (status != "trading" and not include_historical)):
            continue
        rules = None
        order_types = item.get("orderTypes")
        if status == "trading" and isinstance(order_types, list) and "market" in order_types:
            try:
                step = _precision_step(item["quantityDecimals"])
                rules = _rules(item["minOrderInBaseAsset"], item["minOrderInQuoteAsset"], step)
            except (KeyError, TypeError, ValueError, OverflowError):
                pass
        plans[symbol] = MarketPlan("Bitvavo", symbol, _BITVAVO_FLOOR, today, rules, BITVAVO_SOURCE,
                                   status, metadata_sha256=metadata_sha, metadata_observed_at=observed_at,
                                   pair=pair)
    info.update(status="historical_api_available", discovered_active=sum(s == "trading" for s in instruments.values()),
                discovered_inactive=sum(s != "trading" for s in instruments.values()), planned_markets=len(plans),
                metadata_sha256=metadata_sha, metadata_observed_at=observed_at,
                unknown_requested_symbols=sorted(selected - instruments.keys()) if selected else [])
    return tuple(plans[symbol] for symbol in sorted(plans)), info


def _bitstamp_plans(selected, include_historical, today, fetch, cancel):
    _cancelled(cancel)
    info = {
        "status": "unavailable", "metadata_source": BITSTAMP_MARKETS,
        "market_documentation": BITSTAMP_DOCS, "candles_documentation": BITSTAMP_DOCS,
        "request_floor": _BITSTAMP_FLOOR.isoformat(), "request_floor_source": BITSTAMP_LAUNCH,
        "delisted_discovery": "unavailable",
    }
    try:
        raw = fetch(BITSTAMP_MARKETS, max_bytes=2 * 1024 * 1024)
        entries = json.loads(raw)
        if not isinstance(entries, list):
            raise ValueError("invalid_market_metadata")
    except _SOURCE_ERRORS as exc:
        info["metadata_error"] = _source_error(exc)
        return (), info
    metadata_sha = sha256(raw).hexdigest()
    observed_at = datetime.now(UTC).isoformat()
    instruments = {base + "EUR": item for base, item in _bitstamp_catalog(entries).items()
                   if _SYMBOL.fullmatch(base + "EUR")}
    plans = []
    for symbol, item in sorted(instruments.items()):
        status = item["status"]
        if ((selected is not None and symbol not in selected) or today <= _BITSTAMP_FLOOR
                or (status != "online" and not include_historical)):
            continue
        rules = {key: item[key] for key in ("step", "min_base", "min_quote")} if item["eligible"] else None
        plans.append(MarketPlan("Bitstamp", symbol, _BITSTAMP_FLOOR, today, rules, BITSTAMP_SOURCE,
                                status, metadata_sha256=metadata_sha, metadata_observed_at=observed_at,
                                pair=item["pair"]))
    info.update(status="historical_api_available", planned_markets=len(plans),
                discovered_active=sum(item["status"] == "online" for item in instruments.values()),
                discovered_inactive=sum(item["status"] != "online" for item in instruments.values()),
                metadata_sha256=metadata_sha, metadata_observed_at=observed_at,
                unknown_requested_symbols=sorted(selected - instruments.keys()) if selected else [])
    return tuple(plans), info


def discover_plans(*, symbols=None, catalog=(), include_historical=False, today=None,
                   venues=("Binance",), cancel=None, fetch=_fetch_bytes):
    """Discover explicit EUR spot listings and source bounds before fetching bars.

    Binance plans use archive file periods. Public API plans begin at the venue's
    founding year to query the public history, with exact dates established by bars.
    """
    _cancelled(cancel)
    today = _utc_day() if today is None else min(_as_date(today), _utc_day())
    selected = _normalized_symbols(symbols)
    coverage = _catalog_coverage(catalog)
    requested_venues = {venue.strip().lower() for venue in ((venues,) if isinstance(venues, str) else venues)}
    plans = []
    for venue, planner in (("Binance", _binance_plans), ("Bitvavo", _bitvavo_plans),
                           ("Bitstamp", _bitstamp_plans)):
        if venue.lower() in requested_venues:
            _cancelled(cancel)
            selected_plans, coverage[venue] = planner(selected, include_historical, today, fetch, cancel)
            plans.extend(selected_plans)
    if "coinbase" in requested_venues:
        selected_plans, coverage["Coinbase"] = coinbase_history.discover(
            selected, today, fetch, cancel, include_historical=include_historical,
        )
        plans.extend(selected_plans)
    _cancelled(cancel)
    return Discovery(tuple(plans), coverage)


def _parse_bar(row, part):
    if len(row) != 12:
        raise ValueError("invalid_kline_fields")
    opened, closed = int(row[0]), int(row[6])
    scale = 1_000_000 if opened >= 100_000_000_000_000 else 1000
    timestamp = opened // scale
    if (opened % (DAY * scale) or closed != opened + DAY * scale - 1
            or not _timestamp(part.start) <= timestamp < _timestamp(part.end)):
        raise ValueError("invalid_kline_time")
    bar = Bar(timestamp, timestamp + DAY, *map(float, row[1:6]))
    if not bar.volume:
        raise ValueError("zero_volume")
    return bar


def _download_part(part, fetch, cancel):
    _cancelled(cancel)
    url = f"{ARCHIVE}/{part.key}"
    name = part.key.rsplit("/", 1)[-1]
    try:
        manifest = fetch(f"{url}.CHECKSUM", max_bytes=1024)
        match = re.fullmatch(rb"([a-fA-F0-9]{64})[ \t]+\*?([^\r\n]+)\s*", manifest.strip())
        if match is None or match[2] != name.encode("ascii"):
            raise ValueError("invalid_checksum_manifest")
        _cancelled(cancel)
        raw = fetch(url, max_bytes=_ZIP_LIMIT)
        digest = sha256(raw).hexdigest()
        if digest != match[1].decode("ascii").lower():
            raise ValueError("checksum_mismatch")
        bars, rejected = [], 0
        with ZipFile(BytesIO(raw)) as archive:
            entries = archive.infolist()
            if (len(entries) != 1 or entries[0].filename != name.removesuffix(".zip") + ".csv"
                    or entries[0].file_size > _ZIP_LIMIT):
                raise ValueError("unexpected_archive_members")
            with archive.open(entries[0]) as stream, TextIOWrapper(stream, encoding="utf-8-sig", newline="") as csv:
                for index, row in enumerate(reader(csv)):
                    if index >= 32:
                        raise ValueError("archive_has_too_many_rows")
                    try:
                        if index == 0 and row and row[0] == "open_time":
                            continue
                        bar = _parse_bar(row, part)
                        if bars and bar.start <= bars[-1].start:
                            raise ValueError("unordered_or_duplicate_kline")
                        bars.append(bar)
                    except (ValueError, OverflowError):
                        rejected += 1
        return bars, {"url": url, "sha256": digest, "rejected_rows": rejected}, None
    except (*_SOURCE_ERRORS, BadZipFile, CsvError, NotImplementedError) as exc:
        return (), None, {"url": url, "error": _source_error(exc)}


def _fetch_binance(plan, first, last, fetch, cancel):
    lower, upper = _timestamp(first), _timestamp(last)
    bars_by_start = {}
    verified, errors = [], []

    def add_parts(pool, parts):
        for bars, archive, error in pool.map(lambda part: _download_part(part, fetch, cancel), parts):
            if error is not None:
                errors.append(error)
                continue
            verified.append(archive)
            for bar in bars:
                if lower <= bar.start < upper:
                    bars_by_start.setdefault(bar.start, bar)

    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        if first < last:
            monthly = [part for part in plan.monthly if part.start < last and first < part.end]
            add_parts(pool, monthly)
            daily_tail = {part.start: part for part in plan.daily_tail}
            tail_begin = plan.monthly[-1].start if plan.monthly else date.min
            missing_by_month = {}
            wanted = {part.key: part for day, part in daily_tail.items()
                      if first <= day < last and _timestamp(day) not in bars_by_start}
            for timestamp in range(lower, upper, DAY):
                if timestamp not in bars_by_start:
                    day = _EPOCH + timedelta(days=timestamp // DAY)
                    if day < tail_begin:
                        missing_by_month.setdefault(day.replace(day=1), set()).add(day)
            for month, days in missing_by_month.items():
                try:
                    for part in _parts(plan.symbol, "daily", fetch, cancel, month=month):
                        if part.start in days:
                            wanted[part.key] = part
                except _SOURCE_ERRORS as exc:
                    errors.append({"period": month.strftime("%Y-%m"), "error": _source_error(exc)})
            add_parts(pool, sorted(wanted.values(), key=lambda part: part.start))
    return bars_by_start, errors, {
        "archive_documentation": ARCHIVE_DOCS,
        "metadata_source": EXCHANGE_INFO,
        "archive_index_start": plan.start.isoformat(), "archive_index_end": plan.end.isoformat(),
        "verified_archives": verified, "api_responses": [],
    }


def _api_candle_bar(row, *, bitstamp, lower, upper):
    if bitstamp:
        if not isinstance(row, dict) or not isinstance(row.get("timestamp"), str):
            raise ValueError("invalid_candle_fields")
        timestamp = int(row["timestamp"])
        values = [row[key] for key in ("open", "high", "low", "close", "volume")]
    else:
        if (not isinstance(row, list) or len(row) != 6 or type(row[0]) is not int
                or row[0] % 1000):
            raise ValueError("invalid_candle_fields")
        timestamp = row[0] // 1000
        values = row[1:]
    if timestamp % DAY or not lower <= timestamp < upper:
        raise ValueError("invalid_candle_time")
    bar = Bar(timestamp, timestamp + DAY, *map(float, values))
    if not bar.volume:
        raise ValueError("zero_volume")
    return bar


def _fetch_candle_api(plan, first, last, fetch, cancel):
    bitstamp = plan.venue == "Bitstamp"
    bars_by_start, responses, errors = {}, [], []
    endpoint = (BITSTAMP_CANDLES if bitstamp else BITVAVO_CANDLES).format(pair=plan.pair)
    limit = _BITSTAMP_WINDOW if bitstamp else _BITVAVO_WINDOW
    window_start = first
    while window_start < last:
        _cancelled(cancel)
        window_end = min(last, window_start + timedelta(days=limit))
        lower, upper = _timestamp(window_start), _timestamp(window_end)
        if bitstamp:
            # Bitstamp reads backwards from an inclusive end, ignoring start when both exist.
            query = {"step": DAY, "limit": (window_end - window_start).days,
                     "end": upper - DAY, "exclude_current_candle": "true"}
        else:
            query = {"interval": "1d", "limit": limit, "start": lower * 1000, "end": upper * 1000}
        url = f"{endpoint}?{urlencode(query)}"
        try:
            raw = fetch(url, max_bytes=512 * 1024)
            payload = json.loads(raw)
            if bitstamp:
                body = payload.get("data") if isinstance(payload, dict) else None
                pair = f"{plan.symbol[:-3]}/EUR"
                if not isinstance(body, dict) or body.get("market", body.get("pair")) != pair:
                    raise ValueError("unexpected_market_in_candle_response")
                rows = body.get("ohlc")
            else:
                rows = payload
            if not isinstance(rows, list) or len(rows) > query["limit"]:
                raise ValueError("invalid_candle_response")
        except _SOURCE_ERRORS as exc:
            label = _source_error(exc)
            errors.append({"url": url, "error": label})
            if label in ("HTTP 418", "HTTP 429", "bitvavo_rate_limited"):
                break
            window_start = window_end
            continue
        accepted, rejected = {}, 0
        for row in rows:
            try:
                bar = _api_candle_bar(row, bitstamp=bitstamp, lower=lower, upper=upper)
                if bar.start in accepted:
                    raise ValueError("duplicate_candle_time")
                accepted[bar.start] = bar
            except (KeyError, TypeError, ValueError, OverflowError):
                rejected += 1
        bars_by_start.update(accepted)
        responses.append({"url": url, "sha256": sha256(raw).hexdigest(), "rejected_rows": rejected})
        window_start = window_end
    provenance = {
        "archive_documentation": BITSTAMP_DOCS if bitstamp else BITVAVO_DOCS,
        "metadata_source": BITSTAMP_MARKETS if bitstamp else BITVAVO_MARKETS,
        "archive_index_start": None, "archive_index_end": None,
        "verified_archives": [], "api_responses": responses,
    }
    if bitstamp:
        provenance.update(rules_min_base_basis="base_decimals_increment",
                          rules_min_quote_basis="published_current_minimum_order_value_eur")
    return bars_by_start, errors, provenance


def fetch_market(plan, *, start=None, end=None, cancel=None, fetch=_fetch_bytes):
    """Return one market's validated bars. Gaps remain gaps in all source modes."""
    _cancelled(cancel)
    first = max(plan.start, _as_date(start)) if start is not None else plan.start
    last = min(plan.end, _as_date(end)) if end is not None else plan.end
    last = min(last, _utc_day())
    if not _SYMBOL.fullmatch(plan.symbol):
        raise ValueError("invalid_market_symbol")
    if plan.venue == "Binance" and plan.source == SOURCE:
        bars_by_start, errors, source = _fetch_binance(plan, first, last, fetch, cancel)
        success = "verified"
    elif (plan.venue == "Bitvavo" and plan.source == BITVAVO_SOURCE
          and plan.pair == f"{plan.symbol[:-3]}-EUR") or (
              plan.venue == "Bitstamp" and plan.source == BITSTAMP_SOURCE
              and isinstance(plan.pair, str) and re.fullmatch(r"[a-z0-9_]+", plan.pair)):
        bars_by_start, errors, source = _fetch_candle_api(plan, first, last, fetch, cancel)
        success = "observed"
    elif (plan.venue == "Coinbase" and plan.source == coinbase_history.SOURCE
          and plan.pair == f"{plan.symbol[:-3]}-EUR"):
        bars_by_start, errors, source = coinbase_history.fetch_bars(plan, first, last, fetch, cancel)
        success = "observed"
    else:
        raise ValueError("unsupported_market_plan")
    _cancelled(cancel)
    bars = tuple(bars_by_start[ts] for ts in sorted(bars_by_start))
    missing = max(0, (last - first).days) - len(bars)
    inside = (bars[-1].end - bars[0].start) // DAY - len(bars) if bars else None
    return MarketData(bars, plan.rules, {
        "status": ("partial" if missing or errors else success) if bars else "unavailable",
        "venue": plan.venue, "symbol": plan.symbol, "pair": plan.pair, "source": plan.source,
        "metadata_sha256": plan.metadata_sha256, "metadata_observed_at": plan.metadata_observed_at,
        "listing_status": plan.status, "rules_as_of": plan.metadata_observed_at if plan.rules else None,
        "requested_start": first.isoformat(), "requested_end": last.isoformat(),
        "observed_start": _iso_day(bars[0].start) if bars else None,
        "observed_end": _iso_day(bars[-1].end) if bars else None,
        "bars": len(bars), "missing_days": missing, "missing_inside_observed_days": inside,
        "data_sha256": fingerprint(bars) if bars else None,
        "archive_errors": errors, "raw_storage": "memory", **source,
    })
