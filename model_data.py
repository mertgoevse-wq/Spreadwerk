"""Public EUR spot archives, multi-venue daily discovery, and chronologically ordered imports."""
from concurrent.futures import ThreadPoolExecutor
from csv import DictReader
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
import gzip
import hashlib
from http.client import HTTPException
import json
import math
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from model_features import Bar


BINANCE = "https://data-api.binance.vision/api/v3"
DAY = 86_400
SYMBOLS = ("BTCEUR", "ETHEUR")
ALL_CORE_SYMBOLS = (
    "BTCEUR", "ETHEUR", "SOLEUR", "XRPEUR", "LINKEUR",
    "ADAEUR", "DOTEUR", "AVAXEUR", "LTCEUR", "UNIEUR",
)
VENUES = ("Binance", "Kraken", "Coinbase", "Bitstamp", "Bitvavo")
MIN_CONTIGUOUS_BARS = 220
DEFAULT_EUR_RULES = {"step": "0.00001", "min_base": "0.00001", "min_quote": "5.0"}
_KRAKEN_ALIASES = {"BTC": "XBT"}
_HTTP_TIMEOUT = 8


def json_public(path, query):
    url = f"{BINANCE}/{path}?{urlencode(query)}"
    request = Request(url, headers={"User-Agent": "Spreadwerk-Paper/1.0"})
    with urlopen(request, timeout=12) as response:
        payload = response.read(2_097_153)
    if len(payload) > 2_097_152:
        raise ValueError("Antwort der Börse ist zu groß.")
    return json.loads(payload)


def _fetch_bytes(url, *, timeout=_HTTP_TIMEOUT, max_bytes=16_777_216):
    request = Request(url, headers={
        "User-Agent": "Spreadwerk-Paper/1.0",
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
    })
    with urlopen(request, timeout=timeout) as response:
        payload = response.read(max_bytes + 1)
        headers = getattr(response, "headers", None)
        if len(payload) > max_bytes:
            raise ValueError("Antwort der Börse ist zu groß.")
        if headers is not None and headers.get("Content-Encoding") == "gzip":
            payload = gzip.decompress(payload)
            if len(payload) > max_bytes:
                raise ValueError("Entpackte Antwort der Börse ist zu groß.")
    return payload


def _read_staged_json(raw, staging):
    if staging is not None:
        with staging.archive() as path:
            path.write_bytes(raw)
            return json.loads(path.read_bytes())
    return json.loads(raw)


def _extract_binance_rules(instrument):
    if (not isinstance(instrument, dict)
            or instrument.get("quoteAsset") != "EUR"
            or instrument.get("status") != "TRADING"
            or not instrument.get("isSpotTradingAllowed")):
        return None
    filters = {item["filterType"]: item for item in instrument.get("filters", ())
               if isinstance(item, dict) and "filterType" in item}
    lots = filters.get("LOT_SIZE")
    if not lots or "stepSize" not in lots or "minQty" not in lots:
        return None
    notionals = [float(item["minNotional"]) for name, item in filters.items()
                 if name in ("MIN_NOTIONAL", "NOTIONAL") and "minNotional" in item]
    if not notionals:
        return None
    rules = {
        "step": str(lots["stepSize"]),
        "min_base": str(lots["minQty"]),
        "min_quote": str(max(notionals)),
    }
    try:
        values = [Decimal(rules[key]) for key in ("step", "min_base", "min_quote")]
    except (InvalidOperation, ValueError, TypeError):
        return None
    if any(not value.is_finite() or value <= 0 for value in values):
        return None
    return rules


def symbol_rules(symbol):
    instrument, = json_public("exchangeInfo", {"symbol": symbol})["symbols"]
    if instrument["quoteAsset"] != "EUR" or instrument["status"] != "TRADING" or not instrument["isSpotTradingAllowed"]:
        raise ValueError("EUR-Spotmarkt ist derzeit nicht handelbar.")
    filters = {item["filterType"]: item for item in instrument["filters"]}
    lots = filters["LOT_SIZE"]
    notionals = [float(item["minNotional"]) for name, item in filters.items()
                 if name in ("MIN_NOTIONAL", "NOTIONAL") and "minNotional" in item]
    return {
        "step": lots["stepSize"], "min_base": lots["minQty"], "min_quote": str(max(notionals)),
    }


def discover_binance_eur_symbols(staging=None, limit=24):
    """Discover active spot *EUR symbol trading rules on Binance."""
    url = f"{BINANCE}/exchangeInfo?showPermissionSets=false"
    try:
        raw = _fetch_bytes(url, timeout=_HTTP_TIMEOUT)
        payload = _read_staged_json(raw, staging)
    except (OSError, HTTPException, ValueError, TypeError, gzip.BadGzipFile):
        return {}
    if not isinstance(payload, dict) or not isinstance(payload.get("symbols"), list):
        return {}
    found = {}
    for instrument in payload["symbols"]:
        if not isinstance(instrument, dict):
            continue
        symbol = instrument.get("symbol")
        if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9]+EUR", symbol):
            continue
        rules = _extract_binance_rules(instrument)
        if rules is not None:
            found[symbol] = rules
    ordered = {}
    for core in ALL_CORE_SYMBOLS:
        if core in found:
            ordered[core] = found[core]
    for symbol in sorted(found):
        if symbol not in ordered:
            ordered[symbol] = found[symbol]
    if limit is not None and limit > 0:
        ordered = dict(list(ordered.items())[:limit])
    return ordered


def _normalize_pair_symbol(symbol):
    cleaned = re.sub(r"[^A-Z0-9]", "", str(symbol).upper())
    if cleaned.endswith("EUR") and len(cleaned) > 3:
        return cleaned[:-3], cleaned
    if cleaned:
        return cleaned, f"{cleaned}EUR"
    return "", ""


def _validated_daily_bars(raw_rows, start, end):
    by_start = {}
    for row in raw_rows:
        try:
            ts, o, h, l, c, v = row
            ts = int(ts)
            o, h, l, c, v = float(o), float(h), float(l), float(c), float(v)
            if not (start <= ts < end):
                continue
            if not (all(math.isfinite(price) and price > 0 for price in (o, h, l, c))
                    and math.isfinite(v) and v >= 0):
                continue
            if not (l <= min(o, c) <= max(o, c) <= h):
                continue
            by_start[ts] = Bar(ts, ts + DAY, o, h, l, c, v)
        except (TypeError, ValueError, OverflowError):
            continue
    return [by_start[ts] for ts in sorted(by_start)]


def _parse_venue_rows(venue_key, payload):
    if venue_key == "binance":
        if not isinstance(payload, list):
            return ()
        return ((int(item[0]) // 1000, item[1], item[2], item[3], item[4], item[5])
                for item in payload if isinstance(item, (list, tuple)) and len(item) >= 6)
    if venue_key == "kraken":
        if not isinstance(payload, dict) or payload.get("error"):
            return ()
        result = payload.get("result")
        if not isinstance(result, dict):
            return ()
        rows = next((value for key, value in result.items()
                     if key != "last" and isinstance(value, list)), ())
        return ((item[0], item[1], item[2], item[3], item[4], item[6])
                for item in rows if isinstance(item, (list, tuple)) and len(item) >= 7)
    if venue_key == "coinbase":
        # Coinbase Exchange returns [time, low, high, open, close, volume].
        if not isinstance(payload, list):
            return ()
        return ((item[0], item[3], item[2], item[1], item[4], item[5])
                for item in payload if isinstance(item, (list, tuple)) and len(item) >= 6)
    if venue_key == "bitstamp":
        if not isinstance(payload, dict):
            return ()
        rows = (payload.get("data") or {}).get("ohlc")
        if not isinstance(rows, list):
            return ()
        return ((item["timestamp"], item["open"], item["high"], item["low"], item["close"], item["volume"])
                for item in rows if isinstance(item, dict))
    if venue_key == "bitvavo":
        if not isinstance(payload, list):
            return ()
        return ((int(item[0]) // 1000, item[1], item[2], item[3], item[4], item[5])
                for item in payload if isinstance(item, (list, tuple)) and len(item) >= 6)
    return ()


def venue_daily_bars(venue, symbol, start, end, staging=None):
    """Fetch, stage, validate, and chronologically sort daily OHLCV bars from a public venue."""
    venue_key = str(venue).strip().lower()
    base, binance_pair = _normalize_pair_symbol(symbol)
    start, end = int(start), int(end)
    if not base or end <= start:
        return []
    try:
        raw_rows = []
        if venue_key == "binance":
            cursor = start
            for _ in range(20):
                if cursor >= end:
                    break
                query = urlencode({
                    "interval": "1d",
                    "symbol": binance_pair,
                    "limit": 1000,
                    "startTime": cursor * 1000,
                    "endTime": end * 1000 - 1,
                })
                raw = _fetch_bytes(f"{BINANCE}/klines?{query}", timeout=_HTTP_TIMEOUT)
                payload = _read_staged_json(raw, staging)
                if not isinstance(payload, list) or not payload:
                    break
                batch = list(_parse_venue_rows("binance", payload))
                raw_rows.extend(batch)
                last_ts = max((int(item[0]) // 1000 for item in payload if isinstance(item, (list, tuple)) and item),
                              default=cursor)
                next_cursor = last_ts + DAY
                if next_cursor <= cursor or len(payload) < 1000:
                    break
                cursor = next_cursor
        elif venue_key == "kraken":
            kbase = _KRAKEN_ALIASES.get(base, base)
            url = f"https://api.kraken.com/0/public/OHLC?{urlencode({'pair': f'{kbase}EUR', 'interval': 1440})}"
            payload = _read_staged_json(_fetch_bytes(url, timeout=_HTTP_TIMEOUT), staging)
            raw_rows = list(_parse_venue_rows("kraken", payload))
        elif venue_key == "coinbase":
            url = f"https://api.exchange.coinbase.com/products/{base}-EUR/candles?granularity=86400"
            payload = _read_staged_json(_fetch_bytes(url, timeout=_HTTP_TIMEOUT), staging)
            raw_rows = list(_parse_venue_rows("coinbase", payload))
        elif venue_key == "bitstamp":
            url = f"https://www.bitstamp.net/api/v2/ohlc/{base.lower()}eur/?step=86400&limit=1000"
            payload = _read_staged_json(_fetch_bytes(url, timeout=_HTTP_TIMEOUT), staging)
            raw_rows = list(_parse_venue_rows("bitstamp", payload))
        elif venue_key == "bitvavo":
            url = f"https://api.bitvavo.com/v2/{base}-EUR/candles?interval=1d"
            payload = _read_staged_json(_fetch_bytes(url, timeout=_HTTP_TIMEOUT), staging)
            raw_rows = list(_parse_venue_rows("bitvavo", payload))
        else:
            return []
        return _validated_daily_bars(raw_rows, start, end)
    except (OSError, HTTPException, ValueError, KeyError, TypeError, OverflowError, gzip.BadGzipFile):
        return []


def contiguous_daily_bars(bars):
    """Return the longest uninterrupted daily bar span (latest span wins ties)."""
    if not bars:
        return []
    best = []
    current = [bars[0]]
    for prev, bar in zip(bars, bars[1:]):
        if prev.end == bar.start and bar.end - bar.start == DAY:
            current.append(bar)
        else:
            if len(current) >= len(best):
                best = current
            current = [bar]
    if len(current) >= len(best):
        best = current
    return best


def summarize_live_quotes(live_quotes):
    """Compute causal per-symbol spread and orderbook imbalance summary from current live quotes."""
    grouped = {}
    for quote in live_quotes or ():
        if not isinstance(quote, dict):
            continue
        _, symbol = _normalize_pair_symbol(quote.get("symbol", ""))
        if not symbol:
            continue
        try:
            bid = float(quote["bid"])
            ask = float(quote["ask"])
            bid_size = float(quote["bid_size"])
            ask_size = float(quote["ask_size"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (all(math.isfinite(val) and val > 0 for val in (bid, ask, bid_size, ask_size)) and ask >= bid):
            continue
        mid = (bid + ask) / 2.0
        spread_bps = (ask - bid) / mid * 10_000.0
        imbalance = (bid_size - ask_size) / (bid_size + ask_size)
        bucket = grouped.setdefault(symbol, {
            "venues": set(), "spreads": [], "imbalances": [], "mids": [], "bids": [], "asks": [],
        })
        venue = quote.get("venue")
        if isinstance(venue, str) and venue.strip():
            bucket["venues"].add(venue.strip())
        bucket["spreads"].append(spread_bps)
        bucket["imbalances"].append(imbalance)
        bucket["mids"].append(mid)
        bucket["bids"].append(bid)
        bucket["asks"].append(ask)

    summary = {}
    for symbol, bucket in grouped.items():
        count = len(bucket["spreads"])
        summary[symbol] = {
            "venues": sorted(bucket["venues"]),
            "quote_count": count,
            "spread_bps": round(sum(bucket["spreads"]) / count, 4),
            "min_spread_bps": round(min(bucket["spreads"]), 4),
            "imbalance": round(sum(bucket["imbalances"]) / count, 6),
            "mid_price": round(sum(bucket["mids"]) / count, 6),
            "best_bid": max(bucket["bids"]),
            "best_ask": min(bucket["asks"]),
        }
    return summary


def multi_market_dataset(*, scope="all_markets", staging=None, live_quotes=(), max_markets=None):
    """Discover and fetch EUR daily datasets across venues with causal live-quote summary."""
    now = datetime.now(UTC)
    end = int(datetime(now.year, now.month, now.day, tzinfo=UTC).timestamp())
    start = int(datetime(2021, 1, 1, tzinfo=UTC).timestamp())

    discovered = discover_binance_eur_symbols(staging=staging, limit=24)
    if scope == "core":
        targets = list(ALL_CORE_SYMBOLS[:5])
    else:
        targets = list(ALL_CORE_SYMBOLS)
        for symbol in discovered:
            if symbol not in targets:
                targets.append(symbol)

    if max_markets:
        targets = targets[:max(1, int(max_markets))]

    fallback_venues = ("Kraken", "Bitvavo", "Bitstamp", "Coinbase")

    def fetch_market(symbol):
        if discovered:
            venue_order = ("Binance", *fallback_venues) if symbol in discovered else (*fallback_venues, "Binance")
        else:
            venue_order = (*fallback_venues, "Binance")
        best_bars = []
        best_venue = None
        for venue in venue_order:
            bars = contiguous_daily_bars(venue_daily_bars(venue, symbol, start, end, staging=staging))
            if len(bars) >= MIN_CONTIGUOUS_BARS:
                best_bars = bars
                best_venue = venue
                break
        if len(best_bars) < MIN_CONTIGUOUS_BARS:
            return symbol, None
        rules = discovered.get(symbol) or dict(DEFAULT_EUR_RULES)
        return symbol, (best_bars, rules, best_venue)

    dataset = {}
    historical_venues = set()
    with ThreadPoolExecutor(max_workers=min(6, max(1, len(targets)))) as pool:
        for symbol, item in pool.map(fetch_market, targets):
            if item is not None:
                bars, rules, venue = item
                dataset[symbol] = (bars, rules)
                historical_venues.add(venue)

    realtime_summary = summarize_live_quotes(live_quotes)
    live_venues = {venue for info in realtime_summary.values() for venue in info.get("venues", ())}
    all_venues = historical_venues | live_venues
    venues_covered = [venue for venue in VENUES if venue in all_venues]
    for venue in sorted(all_venues):
        if venue not in venues_covered:
            venues_covered.append(venue)
    return dataset, realtime_summary, venues_covered


def public_bars(symbol, start, end):
    cursor = start
    bars = []
    while cursor < end:
        items = json_public("klines", {"interval": "1d", "symbol": symbol, "limit": 1000,
                                       "startTime": cursor * 1000, "endTime": end * 1000 - 1})
        if not items:
            break
        for item in items:
            timestamp = int(item[0]) // 1000
            if timestamp != cursor or timestamp >= end:
                raise ValueError(f"Lücke oder nicht abgeschlossene Kerze bei {symbol}.")
            volume = float(item[5])
            if volume <= 0:
                raise ValueError(f"Nullvolumen bei {symbol}.")
            bars.append(Bar(timestamp, timestamp + DAY, *map(float, item[1:6])))
            cursor += DAY
    if cursor != end:
        raise ValueError(f"Zeitreihe für {symbol} ist unvollständig.")
    return bars


def public_dataset():
    now = datetime.now(UTC)
    end = int(datetime(now.year, now.month, now.day, tzinfo=UTC).timestamp())
    start = int(datetime(2021, 1, 1, tzinfo=UTC).timestamp())
    def fetch(symbol):
        return symbol, (public_bars(symbol, start, end), symbol_rules(symbol))
    with ThreadPoolExecutor(max_workers=2) as pool:
        return dict(pool.map(fetch, SYMBOLS))


def _instant(value):
    item = datetime.fromisoformat(value)
    if item.tzinfo is None:
        raise ValueError("ISO-8601-Zeitstempel mit Zeitzone erforderlich.")
    return int(item.timestamp())


def csv_bars(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        bars = [Bar(_instant(row["start"]), _instant(row["end"]),
                    *(float(row[key]) for key in ("open", "high", "low", "close", "volume")),
                    float(row.get("spread_bps") or "nan"), float(row.get("imbalance") or "nan"))
                for row in DictReader(stream)]
    if any(left.end > right.start for left, right in zip(bars, bars[1:])):
        raise ValueError("Importdatei muss strikt chronologisch und frei von Überlappungen sein.")
    return bars


def fingerprint(bars):
    checksum = hashlib.sha256()
    for bar in bars:
        checksum.update(repr(bar).encode("ascii"))
        checksum.update(b"\n")
    return checksum.hexdigest()
