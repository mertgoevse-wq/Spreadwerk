"""Plan overlapping public EUR spot datasets from Tardis exchange metadata."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from itertools import permutations
from urllib.request import Request

VENUES = ("kraken", "coinbase", "bitstamp", "bitvavo", "binance")
METADATA = "https://api.tardis.dev/v1/exchanges/"
PAIR = re.compile(r"([A-Z0-9]{2,16})-?EUR")
BROAD_MONTHS = 24
BROAD_SYMBOL_LIMIT = 12


@dataclass(frozen=True)
class Job:
    day: date
    symbol: str
    sources: dict

    @property
    def routes(self):
        return permutations(self.sources, 2)


def _venue_catalog(venue, open_url):
    request = Request(METADATA + venue, headers={"Accept": "application/json"})
    with open_url(request, timeout=12) as response:
        payload = json.loads(response.read(5 * 1024 * 1024 + 1))
    datasets = payload["datasets"]
    exported_from = date.fromisoformat(datasets["exportedFrom"][:10])
    exported_until = date.fromisoformat(datasets["exportedUntil"][:10])
    assets = {}
    for item in datasets["symbols"]:
        asset = PAIR.fullmatch(item["id"])
        if asset is None or item["type"] != "spot" or "quotes" not in item["dataTypes"]:
            continue
        base = asset[1]
        if venue == "kraken" and base == "XBT":
            base = "BTC"
        start = max(date.fromisoformat(item["availableSince"][:10]), exported_from)
        end = min(date.fromisoformat(item["availableTo"][:10]), exported_until)
        if start < end:
            assets.setdefault(base, []).append((start, end, item["id"]))
    for entries in assets.values():
        entries.sort(reverse=True)
    return assets


def discover(venues, open_url):
    assets = {}
    errors = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {venue: pool.submit(_venue_catalog, venue, open_url) for venue in venues}
        for venue, future in futures.items():
            try:
                assets[venue] = future.result()
            except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
                if hasattr(exc, "close"):
                    exc.close()
                errors[venue] = type(exc).__name__
    return assets, errors


def public_id(assets, day, symbol, venue):
    for start, end, archive_id in assets.get(venue, {}).get(symbol, ()):
        if start <= day < end:
            return archive_id
    return None


def requested_venues(catalog, broad):
    known = {str(row.get("venue", "")).lower() for row in catalog if isinstance(row, dict)}
    return VENUES if broad else tuple(venue for venue in VENUES if venue in known or venue in VENUES[:2])


def selected_symbols(catalog, available, public_days, core, *, limit=BROAD_SYMBOL_LIMIT):
    # Live catalog entries may describe discovery-only pairs. Dataset metadata independently
    # decides whether a pair has real public coverage across at least two selected venues.
    preference = {row.get("symbol") for row in catalog if isinstance(row, dict)}
    candidates = set().union(*(assets.keys() for assets in available.values()))
    overlap = {}
    for symbol in candidates:
        hits = 0
        for day in public_days:
            count = sum(public_id(available, day, symbol, venue) is not None for venue in available)
            if count >= 2:
                hits += count
        if hits:
            overlap[symbol] = hits
    ranked = sorted(overlap, key=lambda symbol: (symbol not in preference, -overlap[symbol], symbol))
    return tuple(dict.fromkeys((*core, *ranked)))[:limit], len(overlap)
