"""Dynamic EUR spot universe derived from the live market feed.

The universe separates four questions that are often conflated:
coverage (listed), observability (live quotes), research suitability
(depth and multiple venues) and paper tradability (rules + budget).
"""
from __future__ import annotations

import json
from pathlib import Path
from time import time

STABLES = frozenset({
    "USDT", "USDC", "DAI", "TUSD", "FDUSD", "EURC", "PYUSD",
    "USDS", "USDE", "USDG", "USDQ", "RLUSD", "USDP", "GUSD", "EURCV",
    "FRAX", "LUSD", "CRVUSD", "GHO", "EURT", "EURI", "AEUR",
    "EURS", "EUROC", "UST", "USTC",
})


def _value(row, key, default=None):
    if isinstance(row, dict):
        return row.get(key, default)
    return getattr(row, key, default)


def _number(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if number == number and abs(number) != float("inf") else default


class Universe:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "universe.json"
        self._cached = None
        self._cached_at = 0.0

    def _previous(self):
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            keys = payload.get("keys") or []
            return set(keys) if isinstance(keys, list) else set()
        except (OSError, ValueError):
            return set()

    def snapshot(self, frame, *, budget_eur=20.0, force=False):
        now = time()
        if not force and self._cached is not None and now - self._cached_at < 5:
            return self._cached
        quotes = list(frame.get("quotes") or ())
        catalog = list(frame.get("catalog") or ())
        venues = dict(frame.get("venues") or {})

        markets = {}
        for row in quotes:
            venue, symbol = _value(row, "venue"), _value(row, "symbol")
            if not isinstance(venue, str) or not isinstance(symbol, str):
                continue
            bid, ask = _number(_value(row, "bid")), _number(_value(row, "ask"))
            if bid <= 0 or ask <= 0 or ask < bid:
                continue
            mid = (bid + ask) / 2
            depth = min(_number(_value(row, "bid_size")) * bid,
                        _number(_value(row, "ask_size")) * ask)
            market = markets.setdefault(symbol, {
                "symbol": symbol, "quote": "EUR", "venues": {},
                "best_bid": 0.0, "best_ask": float("inf"), "depth_eur": 0.0,
            })
            market["venues"][venue] = {
                "bid": round(bid, 8), "ask": round(ask, 8),
                "spread_bps": round((ask - bid) / mid * 10_000, 2),
                "depth_eur": round(depth, 2),
                "ts": _number(_value(row, "ts")),
            }
            market["best_bid"] = max(market["best_bid"], bid)
            market["best_ask"] = min(market["best_ask"], ask)
            market["depth_eur"] = max(market["depth_eur"], depth)

        rules = {}
        listed = set()
        for row in catalog:
            venue, symbol = _value(row, "venue"), _value(row, "symbol")
            pair = _value(row, "pair")
            if not isinstance(venue, str) or not isinstance(symbol, str) or not isinstance(pair, str):
                continue
            if not pair.endswith("-EUR") and not pair.endswith("EUR"):
                continue
            listed.add(f"{venue}:{symbol}")
            rule = _value(row, "rules")
            rules.setdefault(symbol, {})[venue] = {
                "eligible": bool(_value(row, "eligible", False)),
                "source": _value(row, "source"),
                "min_quote": _number(_value(rule, "min_quote")) if rule else 0.0,
            }

        enriched = []
        for symbol, market in markets.items():
            venue_count = len(market["venues"])
            cross_spread = ((market["best_bid"] - market["best_ask"]) / market["best_ask"] * 10_000
                            if market["best_ask"] not in (0, float("inf")) else None)
            min_quote = max((item["min_quote"] for item in rules.get(symbol, {}).values()), default=0.0)
            tradeable = (venue_count >= 2 and min_quote <= budget_eur and market["depth_eur"] >= 5.0
                         and symbol not in STABLES)
            research = market["depth_eur"] >= 5.0 and (venue_count >= 2 or symbol in rules)
            enriched.append({
                "symbol": symbol,
                "quote": "EUR",
                "venues": sorted(market["venues"]),
                "venue_count": venue_count,
                "best_bid": round(market["best_bid"], 8),
                "best_ask": round(market["best_ask"], 8),
                "cross_spread_bps": round(cross_spread, 2) if cross_spread is not None else None,
                "depth_eur": round(market["depth_eur"], 2),
                "min_quote_eur": round(min_quote, 2),
                "listed_venues": sorted(rules.get(symbol, {})),
                "research_eligible": bool(research),
                "paper_tradeable": bool(tradeable),
                "score": round((cross_spread or -100) + min(market["depth_eur"], 500) / 50, 2),
            })
        enriched.sort(key=lambda item: item["score"], reverse=True)
        current = {f"{venue}:{symbol}" for symbol in markets for venue in markets[symbol]["venues"]}
        previous = self._previous()
        new_keys = sorted(current - previous)
        gone_keys = sorted(previous - current)
        fresh_venues = [name for name, status in venues.items()
                        if isinstance(status, str) and status.startswith("Live")]
        active = sum(1 for item in enriched if item["venues"])
        quality = round(100 * active / max(1, len({symbol for symbol in rules})), 1)
        summary = {
            "symbols": len(enriched),
            "pairs": len(listed),
            "active_markets": active,
            "venues_live": len(fresh_venues),
            "research_eligible": sum(1 for item in enriched if item["research_eligible"]),
            "paper_tradeable": sum(1 for item in enriched if item["paper_tradeable"]),
            "data_quality_pct": min(100.0, quality),
            "quote_currencies": ["EUR"],
            "new_listings": new_keys[:20],
            "delisted": gone_keys[:20],
            "updated_at": now,
        }
        payload = {
            "version": 1,
            "summary": summary,
            "top": enriched[:24],
            "keys": sorted(current),
            "source": "live MarketFeed catalog + quotes",
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            pending = self.path.with_suffix(".tmp")
            pending.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            pending.replace(self.path)
        except OSError:
            pass
        self._cached = {"summary": summary, "top": enriched[:24]}
        self._cached_at = now
        return self._cached
