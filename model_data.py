"""Public EUR spot archives and site-owned, chronologically ordered imports."""
from concurrent.futures import ThreadPoolExecutor
from csv import DictReader
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from model_features import Bar


BINANCE = "https://data-api.binance.vision/api/v3"
DAY = 86_400
SYMBOLS = ("BTCEUR", "ETHEUR")


def json_public(path, query):
    url = f"{BINANCE}/{path}?{urlencode(query)}"
    request = Request(url, headers={"User-Agent": "Spreadwerk-Paper/1.0"})
    with urlopen(request, timeout=12) as response:
        payload = response.read(2_097_153)
    if len(payload) > 2_097_152:
        raise ValueError("Antwort der Börse ist zu groß.")
    return json.loads(payload)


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
