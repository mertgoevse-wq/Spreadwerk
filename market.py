"""Discover native EUR spot markets and publish validated public order books."""

import gzip
import json
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

MAX_AGE_SECONDS = 4.0
INDICATION_AGE_SECONDS = 12.0
KRAKEN_WEBSOCKET = "wss://ws.kraken.com/v2"
COINBASE_WEBSOCKET = "wss://ws-feed.exchange.coinbase.com"
BITSTAMP_WEBSOCKET = "wss://ws.bitstamp.net"
BITSTAMP_MARKETS = "https://www.bitstamp.net/api/v2/markets/"
BITVAVO_MARKETS = "https://api.bitvavo.com/v2/markets"
BITVAVO_TICKERS = "https://api.bitvavo.com/v2/ticker/book"
BINANCE_MARKETS = "https://data-api.binance.vision/api/v3/exchangeInfo?showPermissionSets=false"
BINANCE_TICKERS = "https://data-api.binance.vision/api/v3/ticker/bookTicker"
BINANCE_DEPTH = "https://data-api.binance.vision/api/v3/depth"
BINANCE_STREAM = "wss://data-stream.binance.vision/stream?streams="
BINANCE_PRIORITY = frozenset({"BTC", "ETH", "SOL", "XRP", "LINK"})
BINANCE_DEPTH_LIMIT = 100
BINANCE_BUFFER_LIMIT = 512
VENUES = ("Kraken", "Coinbase", "Bitstamp", "Bitvavo", "Binance")
RETRY_SECONDS = 5.0
HTTP_TIMEOUT_SECONDS = 3.0
METADATA_SECONDS = 60.0
PUBLISH_SECONDS = 0.2
RULE_KEYS = ("min_base", "min_quote", "step")
INDICATIONS = {
    "Bitvavo": (BITVAVO_MARKETS, BITVAVO_TICKERS, "trading", ("market", "bid", "ask", "bidSize", "askSize")),
    "Binance": (BINANCE_MARKETS, BINANCE_TICKERS, "TRADING", ("symbol", "bidPrice", "askPrice", "bidQty", "askQty")),
}


def _number(value):
    if isinstance(value, bool):
        raise TypeError("Expected a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Expected a finite number")
    return number


def _positive(value):
    number = _number(value)
    if number <= 0:
        raise ValueError("Expected a positive number")
    return number


def _rules(min_base, min_quote, step):
    return {
        "min_base": _positive(min_base),
        "min_quote": _positive(min_quote),
        "step": _positive(step),
    }


def _unix_time(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("Market timestamp has no time zone")
    return stamp.timestamp()


def _fresh(source_ts, received):
    return -1.0 <= received - source_ts <= MAX_AGE_SECONDS


def _source_time(value, received):
    source_ts = _unix_time(value)
    if not _fresh(source_ts, received):
        raise ValueError("Market timestamp is outside the usable window")
    return source_ts


def _top(bid, ask, bid_size, ask_size):
    bid, ask, bid_size, ask_size = map(_positive, (bid, ask, bid_size, ask_size))
    if bid >= ask:
        raise ValueError("The bid and ask are not ordered")
    return {"bid": bid, "ask": ask, "bid_size": bid_size, "ask_size": ask_size}


def _book(venue, symbol, bid, ask, bid_size, ask_size, source_ts, received):
    if not _fresh(source_ts, received):
        raise ValueError("Market timestamp is outside the usable window")
    return {
        "venue": venue,
        "symbol": symbol,
        **_top(bid, ask, bid_size, ask_size),
        "ts": min(source_ts, received),
        "source_ts": source_ts,
        "received_at": received,
    }


def _symbol(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{0,39}", value) is not None


def _listing(venue, symbol, pair, status, source, rules=None):
    return dict(
        venue=venue, symbol=symbol, pair=pair, status=str(status or "unknown"),
        source=source, eligible=bool(rules), **(rules or {}),
    )


def _coinbase_catalog(payload):
    if not isinstance(payload, list):
        raise TypeError("Unexpected Coinbase product list")
    rows = {}
    restrictions = ("auction_mode", "cancel_only", "limit_only", "post_only", "trading_disabled")
    for row in payload:
        if not isinstance(row, dict):
            continue
        symbol = row.get("base_currency")
        pair = row.get("id")
        if (not _symbol(symbol) or pair != f"{symbol}-EUR" or row.get("quote_currency") != "EUR"
                or row.get("type", "spot") != "spot"):
            continue
        status = next((flag for flag in restrictions if row.get(flag)), row.get("status"))
        rules = None
        if status == "online":
            try:
                step = row["base_increment"]
                # Exchange publishes a notional minimum for limit orders plus the amount increment.
                rules = _rules(row.get("base_min_size", step), row["min_market_funds"], step)
            except (KeyError, TypeError, ValueError, OverflowError):
                pass
        rows[symbol] = _listing("Coinbase", symbol, pair, status, "order_book", rules)
    return rows


def _precision_step(value):
    if type(value) is not int or not 0 <= value <= 18:
        raise ValueError("Invalid amount decimals")
    return float(f"1e-{value}")


def _bitstamp_catalog(payload):
    if not isinstance(payload, list):
        raise TypeError("Unexpected Bitstamp market list")
    rows = {}
    for row in payload:
        if not isinstance(row, dict):
            continue
        symbol = row.get("base_currency")
        pair = row.get("market_symbol")
        if (not _symbol(symbol) or not isinstance(pair, str) or not re.fullmatch(r"[a-z0-9_]+", pair)
                or row.get("counter_currency") != "EUR" or row.get("market_type") != "SPOT"):
            continue
        rules = None
        status = "online"
        for field in ("trading", "matching", "instant_and_market_orders"):
            if row.get(field) != "Enabled":
                status = field + "_restricted"
                break
        if status == "online":
            try:
                step = _precision_step(row["base_decimals"])
                rules = _rules(step, row["minimum_order_value"], step)
            except (KeyError, TypeError, ValueError, OverflowError):
                pass
        rows[symbol] = _listing("Bitstamp", symbol, pair, status, "order_book", rules)
    return rows


def _binance_rules(filters):
    if not isinstance(filters, list):
        raise ValueError("Unexpected Binance symbol filters")
    by_type = {row["filterType"]: row for row in filters}
    lot = by_type["LOT_SIZE"]
    market_lot = by_type["MARKET_LOT_SIZE"]
    min_base = max(_positive(lot["minQty"]), _nonnegative(market_lot["minQty"]))
    step = Decimal(str(lot["stepSize"]))
    market_step = Decimal(str(market_lot["stepSize"]))
    if (not step.is_finite() or step <= 0 or not market_step.is_finite() or market_step < 0
            or step.adjusted() < -18 or (market_step and market_step.adjusted() < -18)):
        raise ValueError("Invalid Binance quantity increment")
    if market_step:
        a, b = step.as_integer_ratio()
        c, d = market_step.as_integer_ratio()
        step = Decimal(math.lcm(a, c)) / Decimal(math.gcd(b, d))
    minima = [_positive(by_type[name]["minNotional"])
              for name in ("MIN_NOTIONAL", "NOTIONAL") if name in by_type]
    return _rules(min_base, max(minima), step)


def _binance_catalog(payload):
    if not isinstance(payload.get("symbols"), list):
        raise TypeError("Unexpected Binance market list")
    rows = {}
    for row in payload["symbols"]:
        if not isinstance(row, dict):
            continue
        symbol, pair, status = row.get("baseAsset"), row.get("symbol"), row.get("status")
        if (not _symbol(symbol) or not re.fullmatch(r"[A-Z0-9]+", symbol) or pair != f"{symbol}EUR"
                or row.get("quoteAsset") != "EUR" or row.get("isSpotTradingAllowed") is not True):
            continue
        rules = None
        order_types = row.get("orderTypes")
        if (symbol in BINANCE_PRIORITY and status == "TRADING" and isinstance(order_types, list)
                and "MARKET" in order_types and "LIMIT" in order_types):
            try:
                rules = _binance_rules(row["filters"])
            except (AttributeError, InvalidOperation, KeyError, TypeError, ValueError, OverflowError):
                pass
        rows[symbol] = _listing("Binance", symbol, pair, status,
                                "order_book" if rules else "price_indication", rules)
    return rows


def _get_json(url):
    headers = {
        "Accept": "application/json",
        "Cache-Control": "no-cache",
        "User-Agent": "Spreadwerk-Paper-Market-Data/1.0",
    }
    if url.startswith("https://data-api.binance.vision/"):
        headers["Accept-Encoding"] = "gzip"
    request = Request(url, headers=headers, method="GET")
    with urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
        body = response.read()
        received_at = time.time()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return json.loads(body), received_at


def _status_code(error):
    if isinstance(error, HTTPError):
        return error.code
    return getattr(getattr(error, "response", None), "status_code", None)


def _issue(error):
    code = _status_code(error)
    detail = f"HTTP {code}" if code else type(error).__name__
    return f"Nicht verfügbar ({detail})"


def _retry_delay(error, default):
    if _status_code(error) not in (418, 429, 503):
        return default
    response = error if isinstance(error, HTTPError) else error.response
    try:
        return max(60.0, _positive(response.headers.get("Retry-After", 60)))
    except (TypeError, ValueError):
        return 60.0


class _Stream:
    def __init__(self):
        self.listings = {}
        self.subscribed = set()
        self.observed = set()
        self.books = {}

    def catalog(self):
        return {
            symbol: dict(
                listing, subscribed=symbol in self.subscribed,
                observable=symbol in self.observed,
            )
            for symbol, listing in self.listings.items()
        }

    def quotes(self):
        return self.books.copy()

    def desired(self):
        return {symbol for symbol, row in self.listings.items() if row["eligible"]}

    def quote(self, symbol, row):
        if row is None:
            self.books.pop(symbol, None)
            return
        previous = self.books.get(symbol)
        if previous and row["source_ts"] < previous["source_ts"]:
            return
        # Keep an untimestamped or untradeable observation out of the executable array.
        listing = self.listings.get(symbol)
        if listing and listing["eligible"]:
            self.books[symbol] = dict(row, **{key: listing[key] for key in RULE_KEYS})
            self.observed.add(symbol)

    def replace(self, listings):
        for symbol, original in self.listings.items():
            if original != listings.get(symbol):
                self.books.pop(symbol, None)
                self.observed.discard(symbol)
        self.listings = listings
        self.subscribed.intersection_update(self.desired())


class _KrakenQuotes(_Stream):
    def __init__(self):
        super().__init__()
        self.system = None
        self._before_instruments = {}
        self._instrument_snapshot = False

    def quotes(self):
        return super().quotes() if self.system == "online" else {}

    def update(self, message, received):
        channel = message.get("channel")
        if channel == "status":
            self.system = message["data"][0]["system"]
            if self.system != "online":
                self.books.clear()
                self._before_instruments.clear()
                self.observed.clear()
        elif channel == "instrument":
            snapshot = message["type"] == "snapshot"
            listings = {} if snapshot else self.listings.copy()
            for row in message["data"].get("pairs", []):
                listing = self._instrument(row)
                if listing:
                    listings[listing["symbol"]] = listing
            self.replace(listings)
            for symbol in self._before_instruments.keys() & listings.keys():
                self.quote(symbol, self._before_instruments.pop(symbol))
            if snapshot:
                self._instrument_snapshot = True
                self._before_instruments.clear()
        elif channel == "ticker" and self.system == "online":
            for row in message["data"]:
                self._update_book(row, received)
        else:
            return False
        return True

    @staticmethod
    def _instrument(row):
        symbol = row.get("base")
        pair = row.get("symbol")
        if not _symbol(symbol) or row.get("quote") != "EUR" or pair != f"{symbol}/EUR":
            return None
        rules = None
        if row.get("status") == "online":
            try:
                rules = _rules(row["qty_min"], row["cost_min"], row["qty_increment"])
            except (KeyError, TypeError, ValueError, OverflowError):
                pass
        return _listing("Kraken", symbol, pair, row.get("status"), "order_book", rules)

    def _update_book(self, row, received):
        pair = row.get("symbol", "")
        symbol, _, currency = pair.partition("/")
        if currency != "EUR" or not _symbol(symbol):
            return
        if (symbol not in self.listings and self._instrument_snapshot
                or symbol in self.listings and not self.listings[symbol]["eligible"]):
            return
        try:
            source_ts = _source_time(row["timestamp"], received)
        except (KeyError, TypeError, ValueError, OverflowError):
            return
        previous = self.books.get(symbol)
        if previous and source_ts < previous["source_ts"]:
            return
        try:
            book = _book("Kraken", symbol, row["bid"], row["ask"], row["bid_qty"], row["ask_qty"],
                         source_ts, received)
        except (KeyError, TypeError, ValueError, OverflowError):
            book = None
        if symbol in self.listings:
            self.quote(symbol, book)
        elif book:
            self._before_instruments[symbol] = book


class _BookSide:
    def __init__(self, bids, levels):
        self.levels = {}
        self.best = None
        self.select = max if bids else min
        for price, size in levels:
            self.update(price, size)

    def update(self, price, size):
        price, size = _positive(price), _number(size)
        if size < 0:
            raise ValueError("Negative order-book quantity")
        if size:
            self.levels[price] = size
            if self.best is not None:
                self.best = self.select(self.best, price)
        else:
            self.levels.pop(price, None)
            if self.best == price:
                self.best = None

    def top(self):
        if self.best is None:
            self.best = self.select(self.levels, default=None)
        return self.best, self.levels.get(self.best)


def _nonnegative(value):
    number = _number(value)
    if number < 0:
        raise ValueError("Expected a nonnegative number")
    return number


def _binance_id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("Invalid Binance depth update ID or timestamp")
    return value


def _binance_levels(payload, *, snapshot=False):
    if not isinstance(payload, list):
        raise ValueError("Invalid Binance depth levels")
    levels = {}
    for level in payload:
        if not isinstance(level, list) or len(level) != 2:
            raise ValueError("Invalid Binance depth level")
        price = _positive(level[0])
        quantity = (_positive if snapshot else _nonnegative)(level[1])
        if price in levels:
            raise ValueError("Duplicate Binance depth price")
        levels[price] = quantity
    return levels


class _BinanceBook:
    def __init__(self, symbol, snapshot, limit=BINANCE_DEPTH_LIMIT):
        self.symbol = symbol
        self.last_id = _binance_id(snapshot["lastUpdateId"])
        self.event_time = None
        self.best = None
        self.quote = None
        self.sides = []
        for name, bids in (("bids", True), ("asks", False)):
            levels = _binance_levels(snapshot[name], snapshot=True)
            if not levels or len(levels) > limit or list(levels) != sorted(levels, reverse=bids):
                raise ValueError("Invalid Binance depth snapshot")
            # Beyond a full snapshot's worst price, unseen levels may beat an updated level.
            boundary = next(reversed(levels)) if len(levels) == limit else None
            self.sides.append((_BookSide(bids, levels.items()), boundary))
        self._top()

    def _top(self):
        bid, bid_size = self.sides[0][0].top()
        ask, ask_size = self.sides[1][0].top()
        return _top(bid, ask, bid_size, ask_size)

    def apply(self, event, received):
        try:
            self._apply(event, received)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as error:
            self.last_id = None
            self.quote = None
            raise ValueError("Binance depth requires a new snapshot") from error

    def _apply(self, event, received):
        if (self.last_id is None or event["e"] != "depthUpdate" or event["s"] != f"{self.symbol}EUR"):
            raise ValueError("Unexpected Binance depth event")
        first, last = _binance_id(event["U"]), _binance_id(event["u"])
        if first > last or first > self.last_id + 1:
            raise ValueError("Binance depth update gap")
        if last <= self.last_id:
            return
        source_ts = _binance_id(event["E"]) / 1000
        if source_ts > received + 1 or (self.event_time is not None and source_ts < self.event_time):
            raise ValueError("Binance depth event time moved out of sequence")
        for index, (side, boundary) in enumerate(self.sides):
            levels = _binance_levels(event[("b", "a")[index]])
            for price, quantity in levels.items():
                if boundary is None or side.select(boundary, price) == price:
                    side.update(price, quantity)
            if len(side.levels) > 20 * BINANCE_DEPTH_LIMIT:
                raise ValueError("Binance depth window exhausted")
        top = self._top()
        self.last_id, self.event_time = last, source_ts
        if top != self.best:
            self.best = top
            self.quote = (_book("Binance", self.symbol, **top, source_ts=source_ts, received=received)
                          if _fresh(source_ts, received) else None)


class _CoinbaseBooks(_Stream):
    def __init__(self):
        super().__init__()
        self.levels = {}
        self.times = {}

    def replace(self, listings):
        for symbol, original in self.listings.items():
            if original != listings.get(symbol):
                self.levels.pop(symbol, None)
                self.times.pop(symbol, None)
        super().replace(listings)

    def update(self, message, received):
        kind = message.get("type")
        pair = message.get("product_id", "")
        symbol = pair.removesuffix("-EUR")
        listing = self.listings.get(symbol)
        if not listing or listing["pair"] != pair or not listing["eligible"]:
            return
        if kind == "snapshot":
            self.books.pop(symbol, None)
            self.times.pop(symbol, None)
            self.levels[symbol] = {
                "buy": _BookSide(True, message["bids"]),
                "sell": _BookSide(False, message["asks"]),
            }
        elif kind == "l2update" and symbol in self.levels:
            source_ts = _unix_time(message["time"])
            previous = self.times.get(symbol)
            if previous and source_ts < previous:
                # Batches contain absolute level changes. A delayed batch could corrupt later prices.
                raise ValueError("Out-of-order Coinbase book batch")
            self.times[symbol] = source_ts
            for side, price, size in message["changes"]:
                self.levels[symbol][side].update(price, size)
            bid, bid_size = self.levels[symbol]["buy"].top()
            ask, ask_size = self.levels[symbol]["sell"].top()
            try:
                book = _book("Coinbase", symbol, bid, ask, bid_size, ask_size, source_ts, received)
            except (TypeError, ValueError, OverflowError):
                book = None
            self.quote(symbol, book)


def _send(socket, payload):
    socket.send(json.dumps(payload))


def _recv(socket, limit=1.0):
    try:
        message = json.loads(socket.recv(timeout=limit))
    except TimeoutError:
        return None
    if not isinstance(message, dict):
        raise TypeError("Invalid market feed message")
    return message


class MarketFeed:
    """Publish independent timestamped spot quotes and separately label price indications."""

    def __init__(self):
        self._lock = threading.Lock()
        self._stop = None
        self._threads = []
        self._quotes = {venue: {} for venue in VENUES}
        self._catalog = {venue: {} for venue in VENUES}
        self._indications = {venue: {} for venue in VENUES}
        self._binance_reference_catalog = {}
        self._binance_http_not_before = 0.0
        self._venues = dict.fromkeys(VENUES, "Gestoppt")

    def start(self):
        streams = (
            ("Kraken", KRAKEN_WEBSOCKET, self._read_kraken),
            ("Coinbase", COINBASE_WEBSOCKET, self._read_coinbase),
            ("Bitstamp", BITSTAMP_WEBSOCKET, self._read_bitstamp),
        )
        with self._lock:
            if self._stop is not None:
                return
            self._stop = threading.Event()
            self._venues = dict.fromkeys(VENUES, "Verbindet")
            workers = [(venue, self._run_socket, (url, reader)) for venue, url, reader in streams]
            workers.extend((
                ("Bitvavo", self._run_bitvavo, ()),
                ("Binance", self._run_binance, ()),
                ("Binance", self._run_binance_indications, ()),
            ))
            self._threads = [
                threading.Thread(target=run, args=(self._stop, venue, *params),
                                 name=f"market-{venue}", daemon=True)
                for venue, run, params in workers
            ]
            for thread in self._threads:
                thread.start()

    def stop(self):
        with self._lock:
            if self._stop is None:
                return
            self._stop.set()
            self._stop = None
            threads = self._threads
            self._threads = []
            self._quotes = {venue: {} for venue in VENUES}
            self._catalog = {venue: {} for venue in VENUES}
            self._indications = {venue: {} for venue in VENUES}
            self._binance_reference_catalog = {}
            self._venues = dict.fromkeys(VENUES, "Gestoppt")
        deadline = time.monotonic() + 5.0
        for thread in threads:
            thread.join(timeout=max(0, deadline - time.monotonic()))

    def snapshot(self):
        with self._lock:
            now = time.time()
            quotes, catalog, indications = [], [], []
            venues, coverage = dict(self._venues), {}
            for venue in VENUES:
                fresh = [row.copy() for row in self._quotes[venue].values() if 0 <= now - row["ts"] <= MAX_AGE_SECONDS]
                fresh_symbols = {row["symbol"] for row in fresh}
                raw = [row.copy() for row in self._indications[venue].values()
                       if row["symbol"] not in fresh_symbols and 0 <= now - row["received_at"] <= INDICATION_AGE_SECONDS]
                quotes.extend(fresh)
                indications.extend(raw)
                listings = self._catalog[venue]
                if venue == "Binance":
                    observed = {row["symbol"] for row in raw}
                    listings = {**self._binance_reference_catalog, **listings}
                    listings = {symbol: dict(row, observable=row["observable"] or symbol in observed)
                                for symbol, row in listings.items()}
                listed = list(listings.values())
                catalog.extend(row.copy() for row in listed)
                counts = coverage[venue] = {
                    "listed": len(listed), "eligible": sum(row["eligible"] for row in listed),
                    "subscribed": sum(row["subscribed"] for row in listed),
                    "observable": sum(row["observable"] for row in listed),
                    "fresh": len(fresh), "indications": len(raw),
                }
                if venues[venue] == "Live":
                    venues[venue] = (
                        f"Live ({len(fresh)}/{counts['eligible']})" if fresh else "Keine aktuellen Kurse"
                    )
                if venue == "Binance" and raw and not fresh:
                    venues[venue] = f"Preisindikation ({len(raw)}/{len(listed)})"
            return {
                "quotes": quotes, "venues": venues, "catalog": catalog,
                "coverage": coverage, "indications": indications,
            }

    def _publish(self, stop, venue, rows, status, catalog=None, indications=None):
        with self._lock:
            if self._stop is stop:
                self._quotes[venue] = rows
                self._venues[venue] = status
                if catalog is None:
                    catalog = {symbol: dict(row, subscribed=False, observable=False)
                               for symbol, row in self._catalog[venue].items()}
                self._catalog[venue] = catalog
                if indications is not None:
                    self._indications[venue] = indications

    def _report_stream(self, stop, venue, state, status):
        self._publish(stop, venue, state.quotes(), status, state.catalog())

    def _run_socket(self, stop, venue, url, reader):
        try:
            from websockets.exceptions import WebSocketException
            from websockets.sync.client import connect
        except ImportError:
            self._publish(stop, venue, {}, "Nicht verfügbar (websockets fehlt)")
            return
        delay = RETRY_SECONDS
        while not stop.is_set():
            self._publish(stop, venue, {}, "Verbindet")
            started = time.monotonic()
            try:
                with connect(url, open_timeout=5, close_timeout=1, max_size=16_000_000) as socket:
                    reader(socket, stop)
            except (AttributeError, OSError, ValueError, TypeError, KeyError, IndexError,
                    OverflowError, WebSocketException) as error:
                self._publish(stop, venue, {}, _issue(error))
                if time.monotonic() - started > 30:
                    delay = RETRY_SECONDS
                stop.wait(_retry_delay(error, delay))
                delay = min(60, delay * 2)

    def _read_kraken(self, socket, stop):
        state = _KrakenQuotes()
        _send(socket, {"method": "subscribe", "params": {"channel": "instrument", "snapshot": True}})
        requested = set()
        last_message = time.monotonic()
        publish_at, send_at = 0.0, 0.0
        while not stop.is_set():
            now = time.monotonic()
            if now >= send_at:
                desired = state.desired()
                remove = sorted(requested - desired)[:100]
                add = sorted(desired - requested)[:100] if not remove else []
                if add or remove:
                    _send(socket, {
                        "method": "subscribe" if add else "unsubscribe",
                        "params": {"channel": "ticker", "symbol": [f"{symbol}/EUR" for symbol in add or remove],
                                   "event_trigger": "bbo", **({"snapshot": True} if add else {})},
                    })
                    requested.update(add)
                    requested.difference_update(remove)
                send_at = now + 0.15
            message = _recv(socket, 0.15)
            if message is not None:
                last_message = now
                method = message.get("method")
                result = message.get("result") or {}
                if method == "subscribe" and message.get("success") and result.get("channel") == "ticker":
                    symbol = result.get("symbol", "").removesuffix("/EUR")
                    if symbol in requested and symbol in state.listings and state.listings[symbol]["eligible"]:
                        state.subscribed.add(symbol)
                elif method == "subscribe" and message.get("success") is False and not state.listings:
                    raise ValueError("Kraken instrument subscription rejected")
                state.update(message, time.time())
                if message.get("channel") in {"status", "instrument"}:
                    publish_at = 0
            elif now - last_message > 12:
                raise TimeoutError("Kraken stream is idle")
            if now >= publish_at:
                status = "Live" if state.system == "online" else f"Nicht verfügbar ({state.system or 'Marktstatus fehlt'})"
                self._report_stream(stop, "Kraken", state, status)
                publish_at = now + PUBLISH_SECONDS

    def _read_coinbase(self, socket, stop):
        state = _CoinbaseBooks()
        _send(socket, {"type": "subscribe", "channels": ["status", {"name": "heartbeat", "product_ids": ["BTC-EUR"]}]})
        requested = set()
        last_message = time.monotonic()
        publish_at = 0.0
        while not stop.is_set():
            message = _recv(socket)
            now = time.monotonic()
            if message is None:
                if now - last_message > 12:
                    raise TimeoutError("Coinbase stream is idle")
            else:
                last_message = now
                kind = message.get("type")
                if kind == "status":
                    listings = _coinbase_catalog(message["products"])
                    # A rules change also requires a fresh order-book snapshot.
                    changed = {symbol for symbol in requested if state.listings.get(symbol) != listings.get(symbol)}
                    state.replace(listings)
                    desired = state.desired()
                    for method, symbols in (("unsubscribe", (requested - desired) | changed),
                                            ("subscribe", (desired - requested) | (changed & desired))):
                        if symbols:
                            pairs = [f"{symbol}-EUR" for symbol in sorted(symbols)]
                            _send(socket, {"type": method, "channels": ["level2_batch"], "product_ids": pairs})
                    requested = desired
                    self._report_stream(stop, "Coinbase", state, "Live")
                elif kind == "subscriptions":
                    state.subscribed = {
                        pair.removesuffix("-EUR") for channel in message["channels"]
                        if channel["name"] in {"level2_batch", "level2_50"}
                        for pair in channel["product_ids"]
                        if pair.removesuffix("-EUR") in requested
                    }
                elif kind == "error" and not state.listings:
                    raise ValueError("Coinbase market data subscription rejected")
                else:
                    state.update(message, time.time())
            if now >= publish_at:
                status = "Live" if state.listings else "Verbindet"
                self._report_stream(stop, "Coinbase", state, status)
                publish_at = now + PUBLISH_SECONDS

    def _read_bitstamp(self, socket, stop):
        state = _Stream()
        subscribed_pairs = {}
        desired_pairs = {}
        refresh_at, publish_at = 0.0, 0.0
        last_message = time.monotonic()
        while not stop.is_set():
            now = time.monotonic()
            if now >= refresh_at:
                state.replace(_bitstamp_catalog(_get_json(BITSTAMP_MARKETS)[0]))
                desired = {row["pair"]: symbol for symbol, row in state.listings.items() if row["eligible"]}
                for event, pairs in (("bts:unsubscribe", desired_pairs.keys() - desired.keys()),
                                     ("bts:subscribe", desired.keys() - desired_pairs.keys())):
                    for pair in sorted(pairs):
                        if stop.is_set():
                            return
                        _send(socket, {"event": event, "data": {"channel": f"order_book_{pair}"}})
                desired_pairs = desired
                subscribed_pairs = {pair: symbol for pair, symbol in subscribed_pairs.items() if pair in desired}
                refresh_at = time.monotonic() + METADATA_SECONDS
                self._report_stream(stop, "Bitstamp", state, "Live")
            message = _recv(socket)
            if message is None:
                if now - last_message > 35:
                    raise TimeoutError("Bitstamp stream is idle")
            else:
                last_message = now
                event = message.get("event")
                if event == "bts:request_reconnect":
                    raise ConnectionError("Bitstamp requests reconnect")
                pair = message.get("channel", "").removeprefix("order_book_")
                if event == "bts:subscription_succeeded" and pair in desired_pairs:
                    symbol = subscribed_pairs[pair] = desired_pairs[pair]
                    state.subscribed.add(symbol)
                elif event == "data" and pair in subscribed_pairs:
                    symbol = subscribed_pairs[pair]
                    data = message["data"]
                    received = time.time()
                    try:
                        source_ts = _positive(data["microtimestamp"]) / 1_000_000
                        previous = state.books.get(symbol)
                        if not _fresh(source_ts, received) or previous and source_ts < previous["source_ts"]:
                            continue
                        bid, bid_size = data["bids"][0][:2]
                        ask, ask_size = data["asks"][0][:2]
                        book = _book("Bitstamp", symbol, bid, ask, bid_size, ask_size, source_ts, received)
                    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
                        book = None
                    state.quote(symbol, book)
            if now >= publish_at:
                self._report_stream(stop, "Bitstamp", state, "Live")
                publish_at = now + PUBLISH_SECONDS

    def _run_bitvavo(self, stop, venue):
        from bitvavo_market import run_bitvavo
        run_bitvavo(stop, lambda quotes, status, catalog, indications:
                    self._publish(stop, venue, quotes, status, catalog, indications))

    def _get_binance_json(self, url):
        with self._lock:
            remaining = self._binance_http_not_before - time.monotonic()
        if remaining > 0:
            raise HTTPError(url, 429, "Binance public data is cooling down", {"Retry-After": str(remaining)}, None)
        try:
            return _get_json(url)
        except HTTPError as error:
            if error.code in (418, 429, 503):
                with self._lock:
                    self._binance_http_not_before = max(self._binance_http_not_before,
                                                       time.monotonic() + _retry_delay(error, RETRY_SECONDS))
            raise

    def _run_binance(self, stop, venue):
        try:
            from websockets.exceptions import WebSocketException
            from websockets.sync.client import connect
        except ImportError:
            self._publish(stop, venue, {}, "Nicht verfügbar (websockets fehlt)")
            return
        delay = RETRY_SECONDS
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="binance-depth") as requests:
            while not stop.is_set():
                self._publish(stop, venue, {}, "Verbindet", {})
                started = time.monotonic()
                try:
                    state = _Stream()
                    state.replace(_binance_catalog(self._get_binance_json(BINANCE_MARKETS)[0]))
                    streams = {f"{state.listings[symbol]['pair'].lower()}@depth@100ms": symbol
                               for symbol in sorted(state.desired())}
                    self._report_stream(stop, venue, state, "Verbindet")
                    if not streams:
                        stop.wait(METADATA_SECONDS)
                        continue
                    if stop.is_set():
                        return
                    with connect(BINANCE_STREAM + "/".join(streams), open_timeout=5,
                                 close_timeout=1, max_size=2_000_000) as socket:
                        self._read_binance(socket, stop, requests, state, streams)
                except (AttributeError, OSError, ValueError, TypeError, KeyError, IndexError,
                        OverflowError, WebSocketException) as error:
                    self._publish(stop, venue, {}, _issue(error), {})
                    if time.monotonic() - started > 30:
                        delay = RETRY_SECONDS
                    stop.wait(_retry_delay(error, delay))
                    delay = min(60, delay * 2)

    def _read_binance(self, socket, stop, requests, state, streams):
        books, buffers, pending, depth_at = {}, {}, {}, {}
        last_message = time.monotonic()
        refresh_at = last_message + METADATA_SECONDS
        publish_at = 0.0
        active = set(streams.values())
        try:
            while not stop.is_set():
                message = _recv(socket, PUBLISH_SECONDS)
                now = time.monotonic()
                if now >= refresh_at:
                    listings = _binance_catalog(self._get_binance_json(BINANCE_MARKETS)[0])
                    if any(state.listings.get(symbol) != listings.get(symbol) for symbol in BINANCE_PRIORITY):
                        return  # Changed eligibility or order rules require a fresh snapshot.
                    state.replace(listings)
                    refresh_at = time.monotonic() + METADATA_SECONDS
                if message is not None:
                    last_message = now
                    data = message["data"]
                    if data.get("e") == "serverShutdown":
                        raise ConnectionError("Binance requests reconnect")
                    symbol = streams[message["stream"]]
                    pair = state.listings[symbol]["pair"]
                    if data.get("s") != pair or data.get("e") != "depthUpdate":
                        raise ValueError("Unexpected Binance depth stream")
                    received = time.time()
                    state.subscribed.add(symbol)
                    if symbol in books:
                        try:
                            books[symbol].apply(data, received)
                        except ValueError:
                            del books[symbol]
                            publish_at = 0.0
                        state.quote(symbol, books[symbol].quote if symbol in books else None)
                    else:
                        messages = buffers.setdefault(symbol, [])
                        if len(messages) >= BINANCE_BUFFER_LIMIT:
                            raise ValueError("Binance startup depth buffer exceeded")
                        messages.append((data, received))
                elif now - last_message > 15:
                    raise TimeoutError("Binance depth feed is idle")
                for symbol in active:
                    job = pending.get(symbol)
                    if job is not None and job.done():
                        del pending[symbol]
                        messages = buffers.pop(symbol)
                        try:
                            book = _BinanceBook(symbol, job.result()[0])
                            if book.last_id < _binance_id(messages[0][0]["U"]):
                                raise ValueError("Binance snapshot predates the buffered depth window")
                            for event, received in messages:
                                book.apply(event, received)
                            state.quote(symbol, book.quote)
                            books[symbol] = book
                        except (AttributeError, OSError, KeyError, TypeError, ValueError, OverflowError) as error:
                            if _status_code(error) in (418, 429, 503):
                                raise
                    if (symbol not in books and buffers.get(symbol) and symbol not in pending
                            and now >= depth_at.get(symbol, 0)):
                        query = urlencode({"symbol": state.listings[symbol]["pair"],
                                           "limit": BINANCE_DEPTH_LIMIT, "symbolStatus": "TRADING"})
                        pending[symbol] = requests.submit(self._get_binance_json, f"{BINANCE_DEPTH}?{query}")
                        depth_at[symbol] = now + RETRY_SECONDS
                if now >= publish_at:
                    self._report_stream(stop, "Binance", state, "Live")
                    publish_at = now + PUBLISH_SECONDS
        finally:
            self._publish(stop, "Binance", {}, "Verbindet", {})
            for job in pending.values():
                job.cancel()

    def _run_binance_indications(self, stop, venue):
        markets, tickers, trading, fields = INDICATIONS[venue]
        listings = {}
        refresh_at = 0.0
        delay = RETRY_SECONDS
        while not stop.is_set():
            try:
                if time.monotonic() >= refresh_at:
                    listings = _indication_catalog(venue, self._get_binance_json(markets)[0])
                    refresh_at = time.monotonic() + METADATA_SECONDS
                pairs = [row["pair"] for row in listings.values() if row["status"] == trading]
                rows = {}
                if pairs:
                    query = urlencode({"symbols": json.dumps(pairs, separators=(",", ":"))})
                    url = f"{tickers}?{query}" if len(pairs) <= 100 else tickers
                    payload, received = self._get_binance_json(url)
                    rows = _indication_rows(venue, listings, fields, payload, received)
                self._publish_binance_reference(stop, listings, rows)
                delay = RETRY_SECONDS
                stop.wait(4 if pairs else METADATA_SECONDS)
            except (AttributeError, KeyError, OSError, ValueError, TypeError) as error:
                self._publish_binance_reference(stop, listings, {})
                stop.wait(_retry_delay(error, delay))
                delay = min(60, delay * 2)

    def _publish_binance_reference(self, stop, listings, rows):
        with self._lock:
            if self._stop is stop:
                self._binance_reference_catalog = _polled_catalog(listings, {})
                self._indications["Binance"] = rows


def _polled_catalog(listings, rows):
    return {symbol: dict(row, subscribed=False, observable=symbol in rows) for symbol, row in listings.items()}


def _indication_catalog(venue, payload):
    if venue == "Binance":
        return {symbol: _listing(venue, symbol, row["pair"], row["status"], "price_indication")
                for symbol, row in _binance_catalog(payload).items()}
    rows = {}
    for row in payload:
        if not isinstance(row, dict):
            continue
        symbol, quote, pair = row.get("base"), row.get("quote"), row.get("market")
        if not _symbol(symbol) or quote != "EUR" or not isinstance(pair, str):
            continue
        rows[symbol] = _listing(venue, symbol, pair, row.get("status"), "price_indication")
    return rows


def _indication_rows(venue, listings, fields, payload, received):
    if not isinstance(payload, list):
        raise TypeError("Unexpected top-of-book response")
    pair_key, *book_fields = fields
    tradable = INDICATIONS[venue][2]
    by_pair = {listing["pair"]: symbol for symbol, listing in listings.items() if listing["status"] == tradable}
    rows = {}
    for item in payload:
        if not isinstance(item, dict):
            continue
        symbol = by_pair.get(item.get(pair_key))
        if symbol is None:
            continue
        try:
            prices = _top(*(item[key] for key in book_fields))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        rows[symbol] = dict(
            venue=venue, symbol=symbol, pair=listings[symbol]["pair"], **prices,
            received_at=received, source_ts=None, source="price_indication",
        )
    return rows
