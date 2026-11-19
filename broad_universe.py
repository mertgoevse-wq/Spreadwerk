"""Broad public spot universe across EUR, USDT and USDC quotes.

The current paper account settles in EUR. Markets quoted in USDT/USDC are
therefore research candidates with an explicit conversion flag, never silently
treated as native EUR execution.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from math import isfinite, log1p
from pathlib import Path
import time
from urllib.request import Request, urlopen

from universe import STABLES

BASE = "https://data-api.binance.vision/api/v3"
QUOTES = ("EUR", "USDT", "USDC")
FIAT = {"TRY", "BRL", "JPY", "IDR", "UAH", "ARS", "PLN", "RON", "ZAR", "NGN", "RUB", "GBP", "USD"}
LEVERAGED = ("UP", "DOWN", "BULL", "BEAR", "3L", "3S", "5L", "5S")
MIN_VOLUME_EUR = 250_000.0
MAX_MARKETS = 400
CACHE_SECONDS = 600


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if isfinite(number) and number > 0 else 0.0


def _ticker_map(payload):
    rows = payload if isinstance(payload, list) else []
    result = {}
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("symbol"), str):
            result[row["symbol"]] = row
    return result


def _fx(tickers):
    """EUR value of one quote unit, derived only from public EUR/USDT pairs."""
    eurusdt = _number(tickers.get("EURUSDT", {}).get("lastPrice"))
    usdcusdt = _number(tickers.get("USDCUSDT", {}).get("lastPrice")) or 1.0
    rates = {"EUR": 1.0}
    if eurusdt:
        rates["USDT"] = 1 / eurusdt
        rates["USDC"] = usdcusdt / eurusdt
    return rates


def _potential(base, quote, volume_eur):
    if base in STABLES or base in FIAT:
        return False
    if any(base.endswith(suffix) for suffix in LEVERAGED):
        return False
    return volume_eur >= MIN_VOLUME_EUR


def build_snapshot(info, tickers_payload, *, now=None):
    rows = info.get("symbols") if isinstance(info, dict) else []
    tickers = _ticker_map(tickers_payload)
    rates = _fx(tickers)
    markets = []
    for instrument in rows if isinstance(rows, list) else []:
        if not isinstance(instrument, dict):
            continue
        pair = instrument.get("symbol")
        base, quote = instrument.get("baseAsset"), instrument.get("quoteAsset")
        if (instrument.get("status") != "TRADING" or instrument.get("isSpotTradingAllowed") is not True
                or quote not in QUOTES or not isinstance(base, str) or not isinstance(pair, str)):
            continue
        rate = rates.get(quote)
        if not rate:
            continue
        ticker = tickers.get(pair, {})
        price = _number(ticker.get("lastPrice"))
        volume = _number(ticker.get("quoteVolume")) * rate
        if not price or not _potential(base, quote, volume):
            continue
        markets.append({
            "symbol": base, "pair": pair, "quote": quote,
            "price_eur": round(price * rate, 10),
            "volume_eur": round(volume, 2),
            "fx_eur_per_quote": round(rate, 10),
            "execution": "native_eur" if quote == "EUR" else "conversion_required",
            "paper_eligible": quote == "EUR",
            "score": round(log1p(volume) * 10 + (2 if quote == "EUR" else 0), 2),
        })
    markets.sort(key=lambda item: item["score"], reverse=True)
    selected = markets[:MAX_MARKETS]
    stamps = [row.get("closeTime") for row in tickers.values()]
    closed = max((_number(stamp) for stamp in stamps), default=0) / 1000 if stamps else 0
    return {
        "generated_at": (datetime.fromtimestamp(now or time.time(), timezone.utc)
                         .isoformat(timespec="seconds")),
        "market_close_ts": closed or None,
        "summary": {
            "scanned": len(rows) if isinstance(rows, list) else 0,
            "eligible": len(markets),
            "selected": len(selected),
            "by_quote": {quote: sum(1 for item in markets if item["quote"] == quote) for quote in QUOTES},
            "paper_eligible": sum(1 for item in markets if item["paper_eligible"]),
            "min_volume_eur": MIN_VOLUME_EUR,
            "fx": rates,
        },
        "markets": selected,
        "source": "Binance public exchangeInfo + 24h ticker, converted to EUR",
    }


def _fetch(url):
    request = Request(url, headers={"User-Agent": "Spreadwerk/4 broad-universe", "Accept": "application/json"})
    with urlopen(request, timeout=25) as response:
        return json.loads(response.read())


def allocate(payload, budget_eur, *, max_markets=50, max_share=0.05, min_ticket=1.0,
             paper_only=False):
    """Split a research budget across the broad list; execution stays simulated."""
    try:
        budget = float(budget_eur)
    except (TypeError, ValueError):
        raise ValueError("Budget muss eine Zahl sein.") from None
    if not isfinite(budget) or not 10 <= budget <= 1_000_000:
        raise ValueError("Budget muss zwischen 10 und 1.000.000 EUR liegen.")
    markets = [row for row in (payload.get("markets") or [])
               if not paper_only or row.get("paper_eligible")]
    selected = markets[:max(1, min(int(max_markets), MAX_MARKETS))]
    if not selected:
        return {"budget_eur": budget, "deployed_eur": 0.0, "cash_eur": budget, "allocations": []}
    weights = [max(1.0, float(row.get("score") or 0)) for row in selected]
    total = sum(weights)
    cap = budget * max(0.01, min(float(max_share), 1.0))
    allocations = []
    for row, weight in zip(selected, weights):
        amount = min(cap, budget * weight / total)
        amount = round(amount, 2)
        if amount < min_ticket:
            continue
        allocations.append({
            "symbol": row["symbol"], "pair": row["pair"], "quote": row["quote"],
            "amount_eur": amount, "share": round(amount / budget, 4),
            "execution": row["execution"], "paper_eligible": row["paper_eligible"],
        })
    deployed = round(sum(row["amount_eur"] for row in allocations), 2)
    return {"budget_eur": budget, "deployed_eur": deployed,
            "cash_eur": round(budget - deployed, 2), "allocations": allocations}


def snapshot(data_dir, *, force=False):
    path = Path(data_dir) / "broad-universe.json"
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        age = time.time() - float(cached.get("cached_at", 0))
        if not force and 0 <= age < CACHE_SECONDS and cached.get("payload"):
            return cached["payload"]
    except (OSError, TypeError, ValueError):
        cached = None
    try:
        payload = build_snapshot(_fetch(f"{BASE}/exchangeInfo?showPermissionSets=false"),
                                 _fetch(f"{BASE}/ticker/24hr"))
    except (OSError, ValueError, TypeError):
        return (cached or {}).get("payload") or {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "summary": {"scanned": 0, "eligible": 0, "selected": 0, "by_quote": {},
                        "paper_eligible": 0, "min_volume_eur": MIN_VOLUME_EUR, "fx": {}},
            "markets": [], "source": "unavailable",
        }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps({"cached_at": time.time(), "payload": payload}, ensure_ascii=False),
                           encoding="utf-8")
        pending.replace(path)
    except OSError:
        pass
    return payload
