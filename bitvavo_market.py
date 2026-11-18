"""Read current public Bitvavo EUR books and untimestamped price indications."""

import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from market import (
    BITVAVO_MARKETS,
    BITVAVO_TICKERS,
    INDICATIONS,
    METADATA_SECONDS,
    RETRY_SECONDS,
    _Stream,
    _book,
    _fresh,
    _get_json,
    _indication_rows,
    _issue,
    _listing,
    _precision_step,
    _retry_delay,
    _rules,
    _status_code,
    _symbol,
)

PRIORITY_SYMBOLS = frozenset({"BTC", "ETH", "SOL", "XRP", "LINK"})
BOOK_URL = "https://api.bitvavo.com/v2/{pair}/book?depth=1"
BOOK_INTERVAL = 1.0
INDICATION_INTERVAL = 2.0
CLOCK_SKEW_SECONDS = 1.0
INVALID_DATA = (IndexError, KeyError, OverflowError, TypeError, ValueError)
REQUEST_ERRORS = (OSError, *INVALID_DATA)


def _bitvavo_catalog(payload):
    if not isinstance(payload, list):
        raise TypeError("Unexpected Bitvavo market list")
    listings = {}
    for row in payload:
        if not isinstance(row, dict):
            continue
        symbol, pair, status = row.get("base"), row.get("market"), row.get("status")
        if not _symbol(symbol) or row.get("quote") != "EUR" or pair != f"{symbol}-EUR":
            continue
        rules = None
        order_types = row.get("orderTypes")
        if symbol in PRIORITY_SYMBOLS and status == "trading" and isinstance(order_types, list) and "market" in order_types:
            try:
                step = _precision_step(row["quantityDecimals"])
                rules = _rules(row["minOrderInBaseAsset"], row["minOrderInQuoteAsset"], step)
            except INVALID_DATA:
                pass
        source = "order_book" if rules else "price_indication"
        listings[symbol] = _listing("Bitvavo", symbol, pair, status, source, rules)
    return listings


class _BitvavoBooks(_Stream):
    def __init__(self):
        super().__init__()
        self.watermarks = {}

    def replace(self, listings):
        for symbol in self.listings:
            if self.listings[symbol] != listings.get(symbol):
                self.watermarks.pop(symbol, None)
        super().replace(listings)

    def update(self, symbol, payload, started, received):
        listing = self.listings.get(symbol)
        if not listing or not listing["eligible"]:
            return
        try:
            if payload["market"] != listing["pair"]:
                raise ValueError("Bitvavo snapshot is for a different market")
            stamp, nonce = payload["timestamp"], payload["nonce"]
            if type(stamp) is not int or type(nonce) is not int or stamp <= 0 or nonce < 0:
                raise ValueError("Invalid Bitvavo snapshot timestamp or sequence")
            source_ts = stamp / 1_000_000_000
            if not _fresh(source_ts, received) or source_ts < started - CLOCK_SKEW_SECONDS:
                raise ValueError("Bitvavo snapshot is outside the current request window")
            previous_stamp, previous_nonce = self.watermarks.get(symbol, (0, -1))
            if stamp <= previous_stamp or nonce < previous_nonce:
                raise ValueError("Bitvavo snapshot did not advance")
            self.watermarks[symbol] = (stamp, nonce)
            bid, bid_size = payload["bids"][0]
            ask, ask_size = payload["asks"][0]
            book = _book("Bitvavo", symbol, bid, ask, bid_size, ask_size, source_ts, received)
        except INVALID_DATA:
            book = None
        self.quote(symbol, book)


def _request_book(pair):
    started = time.time()
    payload, received = _get_json(BOOK_URL.format(pair=pair))
    return payload, started, received


def run_bitvavo(stop, publish):
    """Poll one-level snapshots and keep bulk indications available as fallback."""
    state = _BitvavoBooks()
    metadata_at, indication_at = 0.0, 0.0
    metadata_delay = RETRY_SECONDS
    indications = {}
    fields = INDICATIONS["Bitvavo"][3]
    # A depth request costs one point. Five depth requests per second plus the
    # bulk and metadata calls stay below the public 1,000 points/minute limit.
    with ThreadPoolExecutor(max_workers=len(PRIORITY_SYMBOLS) + 1) as pool:
        while not stop.is_set():
            now = time.monotonic()
            if now >= metadata_at:
                try:
                    state.replace(_bitvavo_catalog(_get_json(BITVAVO_MARKETS)[0]))
                except REQUEST_ERRORS as error:
                    state.books.clear()
                    publish({}, _issue(error), state.catalog(), indications)
                    stop.wait(_retry_delay(error, metadata_delay))
                    metadata_delay = min(60, metadata_delay * 2)
                    continue
                indications = {symbol: row for symbol, row in indications.items()
                               if state.listings.get(symbol, {}).get("status") == "trading"}
                metadata_at = time.monotonic() + METADATA_SECONDS
                metadata_delay = RETRY_SECONDS
            if stop.is_set():
                return
            now = time.monotonic()
            jobs = {pool.submit(_request_book, state.listings[symbol]["pair"]): symbol
                    for symbol in state.desired()}
            if now >= indication_at:
                jobs[pool.submit(_get_json, BITVAVO_TICKERS)] = None
                indication_at = now + INDICATION_INTERVAL
            issue, cooldown = None, 0.0
            for request in as_completed(jobs):
                symbol = jobs[request]
                try:
                    result = request.result()
                    if symbol is None:
                        indications = _indication_rows("Bitvavo", state.listings, fields, *result)
                    else:
                        state.update(symbol, *result)
                except REQUEST_ERRORS as error:
                    if symbol is not None:
                        state.quote(symbol, None)
                    issue = _issue(error)
                    if _status_code(error) in (418, 429, 503):
                        cooldown = max(cooldown, _retry_delay(error, RETRY_SECONDS))
            if stop.is_set():
                return
            if cooldown:
                state.books.clear()
            status = issue or "Keine aktuellen Kurse"
            if state.books:
                status = "Live"
            elif indications and not cooldown:
                status = f"Preisindikation ({len(indications)}/{len(state.listings)})"
            catalog = state.catalog()
            for symbol in indications:
                catalog[symbol]["observable"] = True
            publish(state.quotes(), status, catalog, indications)
            stop.wait(max(cooldown, BOOK_INTERVAL - (time.monotonic() - now)))
