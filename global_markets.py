"""World-market coverage for equities, indices, commodities and FX.

The crypto venues in :mod:`market` only quote EUR pairs around the clock.  This
module adds the rest of the investable world with public Yahoo Finance daily
charts: US and European single stocks, the major indices, gold/silver/oil and
the main FX crosses.  Everything is daily, cached locally and bounded, so a
research run never depends on a paid key and never grows without a limit.

The cache is deliberately small: one compact JSON file per instrument with at
most :data:`MAX_BARS` adjusted daily bars.  :meth:`WorldMarkets.refresh` also
removes files that no longer belong to the catalog.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from math import isfinite, sqrt
from pathlib import Path
from statistics import fmean
from threading import Event, RLock, Thread
from time import sleep, time
from urllib.parse import quote
from urllib.request import Request, urlopen

from model_features import Bar

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Spreadwerk/3 world-market research"
MAX_BYTES = 4 * 1024 * 1024
MAX_BARS = 2_700
RANGE = "10y"
DEFAULT_TTL = 6 * 3600
REFRESH_SECONDS = 1_800
# Daily research rejects exchange minimums; the accounting is fractional.
RULES = {"step": 1e-8, "min_base": 0.0, "min_quote": 0.0}


@dataclass(frozen=True)
class Instrument:
    symbol: str
    name: str
    category: str
    currency: str
    weight: int = 0
    note: str = ""

    def as_dict(self):
        return {"symbol": self.symbol, "name": self.name, "category": self.category,
                "currency": self.currency, "weight": self.weight, "note": self.note}


CATALOG = (
    # US megacaps and market leaders.
    Instrument("NVDA", "NVIDIA", "Aktien USA", "USD", 100, "KI-Chips"),
    Instrument("AAPL", "Apple", "Aktien USA", "USD", 99),
    Instrument("MSFT", "Microsoft", "Aktien USA", "USD", 98),
    Instrument("GOOGL", "Alphabet", "Aktien USA", "USD", 97),
    Instrument("AMZN", "Amazon", "Aktien USA", "USD", 96),
    Instrument("META", "Meta Platforms", "Aktien USA", "USD", 95),
    Instrument("TSLA", "Tesla", "Aktien USA", "USD", 94),
    Instrument("AMD", "AMD", "Aktien USA", "USD", 93),
    Instrument("AVGO", "Broadcom", "Aktien USA", "USD", 92),
    Instrument("TSM", "TSMC (ADR)", "Aktien USA", "USD", 91),
    Instrument("JPM", "JPMorgan Chase", "Aktien USA", "USD", 90),
    Instrument("XOM", "Exxon Mobil", "Aktien USA", "USD", 89),
    Instrument("LLY", "Eli Lilly", "Aktien USA", "USD", 88),
    Instrument("V", "Visa", "Aktien USA", "USD", 87),
    Instrument("MA", "Mastercard", "Aktien USA", "USD", 86),
    Instrument("WMT", "Walmart", "Aktien USA", "USD", 85),
    Instrument("COST", "Costco", "Aktien USA", "USD", 84),
    Instrument("NFLX", "Netflix", "Aktien USA", "USD", 83),
    Instrument("ORCL", "Oracle", "Aktien USA", "USD", 82),
    # Europe.
    Instrument("SAP.DE", "SAP", "Aktien Europa", "EUR", 80, "DAX"),
    Instrument("SIE.DE", "Siemens", "Aktien Europa", "EUR", 79, "DAX"),
    Instrument("ALV.DE", "Allianz", "Aktien Europa", "EUR", 78, "DAX"),
    Instrument("ASML.AS", "ASML", "Aktien Europa", "EUR", 77),
    Instrument("MC.PA", "LVMH", "Aktien Europa", "EUR", 76),
    Instrument("NESN.SW", "Nestlé", "Aktien Europa", "CHF", 75),
    Instrument("NOVN.SW", "Novartis", "Aktien Europa", "CHF", 74),
    Instrument("NOVO-B.CO", "Novo Nordisk", "Aktien Europa", "DKK", 73),
    Instrument("AZN.L", "AstraZeneca", "Aktien Europa", "GBP", 72),
    Instrument("SHEL.L", "Shell", "Aktien Europa", "GBP", 71),
    # Indices.
    Instrument("^GSPC", "S&P 500", "Indizes", "USD", 70),
    Instrument("^NDX", "Nasdaq 100", "Indizes", "USD", 69),
    Instrument("^DJI", "Dow Jones", "Indizes", "USD", 68),
    Instrument("^GDAXI", "DAX", "Indizes", "EUR", 67),
    Instrument("^STOXX50E", "Euro Stoxx 50", "Indizes", "EUR", 66),
    Instrument("^FTSE", "FTSE 100", "Indizes", "GBP", 65),
    Instrument("^FCHI", "CAC 40", "Indizes", "EUR", 64),
    Instrument("^N225", "Nikkei 225", "Indizes", "JPY", 63),
    Instrument("^HSI", "Hang Seng", "Indizes", "HKD", 62),
    # Commodities.
    Instrument("GC=F", "Gold", "Rohstoffe", "USD", 60, "Unze"),
    Instrument("SI=F", "Silber", "Rohstoffe", "USD", 59, "Unze"),
    Instrument("PL=F", "Platin", "Rohstoffe", "USD", 58),
    Instrument("CL=F", "Rohöl WTI", "Rohstoffe", "USD", 57, "Barrel"),
    Instrument("BZ=F", "Brent", "Rohstoffe", "USD", 56, "Barrel"),
    Instrument("NG=F", "Erdgas", "Rohstoffe", "USD", 55),
    Instrument("HG=F", "Kupfer", "Rohstoffe", "USD", 54),
    Instrument("ZC=F", "Mais", "Rohstoffe", "USD", 53),
    Instrument("ZW=F", "Weizen", "Rohstoffe", "USD", 52),
    # FX crosses (EUR base).
    Instrument("EURUSD=X", "EUR/USD", "Devisen", "USD", 50),
    Instrument("EURJPY=X", "EUR/JPY", "Devisen", "JPY", 49),
    Instrument("EURGBP=X", "EUR/GBP", "Devisen", "GBP", 48),
    Instrument("EURCHF=X", "EUR/CHF", "Devisen", "CHF", 47),
    Instrument("EURCNY=X", "EUR/CNY", "Devisen", "CNY", 46),
    # Crypto reference in USD, the EUR venues stay in market.py.
    Instrument("BTC-USD", "Bitcoin", "Krypto", "USD", 40),
    Instrument("ETH-USD", "Ethereum", "Krypto", "USD", 39),
    Instrument("SOL-USD", "Solana", "Krypto", "USD", 38),
    Instrument("XRP-USD", "XRP", "Krypto", "USD", 37),
)
BY_SYMBOL = {item.symbol: item for item in CATALOG}
CATEGORY_ORDER = ("Aktien USA", "Aktien Europa", "Indizes", "Rohstoffe", "Devisen", "Krypto")


class WorldMarketError(ValueError):
    """A chart could not be read or validated."""


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) and number > 0 else None


def parse_chart(payload: dict, *, now: float | None = None) -> list[Bar]:
    """Turn one Yahoo chart response into ordered, adjusted daily bars.

    ``adjclose`` is applied to the whole OHLC row, so splits and dividends stay
    consistent with the close while the candle keeps a valid high/low order.
    """
    now = time() if now is None else now
    try:
        result = payload["chart"]["result"][0]
        stamps = result["timestamp"]
        quote_row = result["indicators"]["quote"][0]
        opens, highs = quote_row["open"], quote_row["high"]
        lows, closes = quote_row["low"], quote_row["close"]
        volumes = quote_row.get("volume") or [0] * len(stamps)
        adjusted = (result["indicators"].get("adjclose") or [{}])[0].get("adjclose") or closes
    except (KeyError, IndexError, TypeError) as exc:
        raise WorldMarketError("Kursantwort ohne verwertbare Tagesdaten.") from exc
    if not all(len(row) == len(stamps) for row in (opens, highs, lows, closes, volumes, adjusted)):
        raise WorldMarketError("Kursantwort mit ungleichen Spalten.")
    days = {}
    for index, stamp in enumerate(stamps):
        try:
            moment = int(stamp)
        except (TypeError, ValueError):
            continue
        start = (moment // 86_400) * 86_400
        if start + 86_400 > now + 60:
            # Drop the currently forming daily bar; it would look like a signal.
            continue
        open_, high, low, close = (_number(opens[index]), _number(highs[index]),
                                   _number(lows[index]), _number(closes[index]))
        if None in (open_, high, low, close):
            continue
        factor = _number(adjusted[index])
        scale = factor / close if factor and close > 0 else 1
        values = (open_ * scale, high * scale, low * scale, close * scale)
        if not values[2] <= min(values[0], values[3]) <= max(values[0], values[3]) <= values[1]:
            continue
        volume = volumes[index] if index < len(volumes) else 0
        volume = max(0.0, float(volume)) if isinstance(volume, (int, float)) else 0.0
        days[start] = Bar(start, start + 86_400, *values, volume)
    bars = [days[key] for key in sorted(days)]
    return bars[-MAX_BARS:]


def fetch_chart(symbol: str, *, timeout: float = 15.0) -> list[Bar]:
    """Fetch one adjusted daily chart from public Yahoo Finance."""
    query = f"?range={RANGE}&interval=1d&includePrePost=false&events=div%2Csplits"
    request = Request(CHART_URL.format(symbol=quote(symbol, safe="=.-")) + query,
                      headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urlopen(request, timeout=timeout) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise WorldMarketError("Kursantwort zu groß.")
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise WorldMarketError("Kursantwort ist kein JSON.") from exc
    return parse_chart(payload)


def _slug(symbol: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", symbol).strip("_") or "market"


def _iso(stamp):
    return datetime.fromtimestamp(stamp, UTC).isoformat(timespec="seconds") if stamp else None


def _change(closes, lookback):
    if len(closes) <= lookback or closes[-lookback - 1] <= 0:
        return None
    return round((closes[-1] / closes[-lookback - 1] - 1) * 100, 4)


def _volatility(closes):
    if len(closes) < 21:
        return None
    returns = [closes[index] / closes[index - 1] - 1
               for index in range(len(closes) - 20, len(closes)) if closes[index - 1] > 0]
    if len(returns) < 2:
        return None
    mean = fmean(returns)
    spread = sqrt(sum((value - mean) ** 2 for value in returns) / (len(returns) - 1))
    return round(spread * sqrt(252) * 100, 3)


class WorldMarkets:
    """Bounded local cache plus a compact dashboard snapshot."""

    def __init__(self, data_dir, *, fetcher=None, ttl=DEFAULT_TTL, clock=time):
        self.directory = Path(data_dir) / "global"
        self.fetcher = fetcher or fetch_chart
        self.ttl = float(ttl)
        self.clock = clock
        self._lock = RLock()
        self._series = {}
        self._snapshot = (0.0, None)
        self._stopped = Event()
        self._wake = Event()
        self._thread = None
        self._force = False
        self._status = {"state": "idle", "last_run": None, "ok": 0, "cached": 0,
                        "failed": 0, "errors": {}, "message": "Noch keine Weltmarktdaten."}

    # -- cache ---------------------------------------------------------
    def _path(self, symbol):
        return self.directory / f"{_slug(symbol)}.json"

    def _mtime(self, symbol):
        try:
            return self._path(symbol).stat().st_mtime
        except OSError:
            return 0.0

    def stored_at(self, symbol):
        return self._mtime(symbol)

    def series(self, symbol):
        symbol = str(symbol)
        with self._lock:
            if symbol in self._series:
                return self._series[symbol]
        try:
            payload = json.loads(self._path(symbol).read_text(encoding="utf-8"))
            rows = payload.get("bars") if isinstance(payload, dict) else None
            bars = [Bar(int(row[0]), int(row[0]) + 86_400, *(float(value) for value in row[1:6]))
                    for row in rows if isinstance(row, (list, tuple)) and len(row) >= 6]
        except (OSError, ValueError, TypeError):
            bars = []
        with self._lock:
            self._series[symbol] = bars
        return bars

    def _write(self, symbol, bars, fetched_at):
        payload = {"symbol": symbol, "fetched_at": fetched_at, "currency": BY_SYMBOL[symbol].currency,
                   "bars": [[bar.start, bar.open, bar.high, bar.low, bar.close, bar.volume]
                            for bar in bars]}
        self.directory.mkdir(parents=True, exist_ok=True)
        pending = self._path(symbol).with_suffix(".tmp")
        try:
            pending.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
            pending.replace(self._path(symbol))
            return True
        except OSError:
            pending.unlink(missing_ok=True)
            return False

    # -- refresh -------------------------------------------------------
    def refresh(self, *, force=False, symbols=None, sleep_seconds=0.12):
        wanted = [BY_SYMBOL[name] for name in (symbols or BY_SYMBOL) if name in BY_SYMBOL]
        now = self.clock()
        fresh = cached = failed = 0
        errors = {}
        for item in wanted:
            if self._stopped.is_set():
                break
            age = now - self._mtime(item.symbol)
            if not force and 0 <= age < self.ttl:
                cached += 1
                continue
            try:
                bars = self.fetcher(item.symbol)
                if len(bars) < 60:
                    raise WorldMarketError("Zu wenige Tageskerzen.")
                if not self._write(item.symbol, bars, now):
                    raise WorldMarketError("Zwischenspeicher nicht schreibbar.")
                with self._lock:
                    self._series[item.symbol] = bars
                fresh += 1
            except (OSError, ValueError, TypeError) as exc:
                failed += 1
                errors[item.symbol] = str(exc)[:120]
            if sleep_seconds:
                sleep(sleep_seconds)
        known = {self._path(symbol).name for symbol in BY_SYMBOL}
        try:
            for path in self.directory.glob("*.json"):
                if path.name in known:
                    continue
                # Never delete research caches that happen to live in the same
                # directory (SEC earnings/fundamentals, auctions, option chains,
                # transcripts, ECB FX, curves).  Only orphaned *market* caches
                # have the symbol/fetched_at/bars envelope written by _write().
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError, TypeError):
                    continue
                if (isinstance(payload, dict) and "symbol" in payload
                        and "fetched_at" in payload and "bars" in payload):
                    path.unlink(missing_ok=True)
        except OSError:
            pass
        with self._lock:
            self._snapshot = (0.0, None)
            self._status = {
                "state": "ready" if fresh or cached else "unavailable",
                "last_run": now, "ok": fresh, "cached": cached, "failed": failed,
                "errors": errors,
                "message": (f"{fresh} aktualisiert, {cached} aus dem Zwischenspeicher"
                            + (f", {failed} nicht erreichbar" if failed else ".")),
            }
        return dict(self._status)

    def request_refresh(self):
        with self._lock:
            self._force = True
        self._wake.set()

    def start(self):
        if self._thread is not None:
            return
        self._thread = Thread(target=self._loop, daemon=True, name="world-markets")
        self._thread.start()

    def stop(self):
        self._stopped.set()
        self._wake.set()

    def _loop(self):
        while not self._stopped.is_set():
            with self._lock:
                force, self._force = self._force, False
            try:
                self.refresh(force=force)
            except Exception:  # A research cache must never take the service down.
                pass
            self._wake.wait(REFRESH_SECONDS)
            self._wake.clear()

    # -- read models ---------------------------------------------------
    def snapshot(self):
        now = self.clock()
        with self._lock:
            stamped, cached = self._snapshot
            if cached is not None and now - stamped < 5:
                return cached
        rows = []
        for item in CATALOG:
            bars = self.series(item.symbol)
            if not bars:
                continue
            closes = [bar.close for bar in bars]
            last, previous = closes[-1], closes[-2] if len(closes) > 1 else closes[-1]
            day = round((last / previous - 1) * 100, 4) if previous else None
            sma50 = fmean(closes[-50:]) if len(closes) >= 50 else None
            sma200 = fmean(closes[-200:]) if len(closes) >= 200 else None
            trend = ("aufwärts" if sma50 and sma200 and sma50 > sma200 and last > sma200
                     else "abwärts" if sma50 and sma200 and sma50 < sma200 and last < sma200
                     else "seitwärts")
            stored = self._mtime(item.symbol)
            rows.append({
                **item.as_dict(), "price": round(last, 6), "change_pct": day,
                "change_5d_pct": _change(closes, 5), "change_20d_pct": _change(closes, 20),
                "change_60d_pct": _change(closes, 60), "change_252d_pct": _change(closes, 252),
                "volatility_20d_pct": _volatility(closes), "trend": trend,
                "bars": len(bars), "updated_at": stored or None,
                "data_from": _iso(bars[0].start), "data_until": _iso(bars[-1].end),
                "stale": bool(stored and now - stored > 2 * 86_400),
            })
        order = {name: index for index, name in enumerate(CATEGORY_ORDER)}
        rows.sort(key=lambda row: (order.get(row["category"], 99), -row["weight"]))
        counts = {name: sum(1 for row in rows if row["category"] == name) for name in CATEGORY_ORDER}
        rising = sum(1 for row in rows if (row["change_pct"] or 0) > 0)
        # Interleave categories so the compact rail shows stocks, gold, indices and FX.
        buckets = {name: [row for row in rows if row["category"] == name] for name in CATEGORY_ORDER}
        highlights, depth = [], 0
        while len(highlights) < 14 and any(len(bucket) > depth for bucket in buckets.values()):
            for name in CATEGORY_ORDER:
                if len(buckets[name]) > depth:
                    highlights.append(buckets[name][depth])
            depth += 1
        payload = {
            "status": dict(self._status), "updated_at": max((row["updated_at"] or 0 for row in rows),
                                                            default=0) or None,
            "count": len(rows), "catalog_count": len(CATALOG), "rising": rising,
            "categories": counts,
            "markets": rows[:60], "highlights": highlights[:14],
            "source": "Yahoo Finance Tagesdaten · lokaler Zwischenspeicher",
            "note": "Tageskerzen in Landeswährung, keine Echtgeldorder.",
        }
        with self._lock:
            self._snapshot = (now, payload)
        return payload

    def dataset(self, symbols=None, *, min_bars=400):
        """Bars and fractional rules for the shared backtest engine."""
        selected = symbols or [item.symbol for item in CATALOG]
        out = {}
        for symbol in selected:
            bars = self.series(symbol)
            if len(bars) >= min_bars:
                out[symbol] = (bars, dict(RULES))
        return out
