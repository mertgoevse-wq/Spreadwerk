"""Crypto funding/basis carry research with an explicit execution boundary.

The trade is a delta-neutral position: long spot, short the USDⓈ-M perpetual.
A positive funding rate is paid by longs to shorts, so the short leg can earn
carry while the spot leg hedges the price direction.  The report measures not
only that gross funding, but also the basis change between the two legs and
four fee legs around entry and exit.

Signals at a UTC close use only funding observations up to that close.  Entry
and exit happen at the *next* available daily open.  The last 40 % of trades is
reported as an untouched holdout, but no result here grants order permission.
"""
from __future__ import annotations

import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from model_features import Bar

DAY_MS = 86_400_000
CACHE_DIR = "funding"
CACHE_MAX_AGE = 24 * 3600
FAPI = "https://fapi.binance.com"
SPOT = "https://data-api.binance.vision/api/v3"
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT")
DEFAULT_COSTS_BPS = 10.0
DEFAULT_HOLD_DAYS = 14
DEFAULT_LOOKBACK_DAYS = 5
DEFAULT_ENTRY_BPS = 0.5
DEFAULT_MIN_TRADES = 8
HOLDOUT_SHARE = 0.40
MIN_FUNDING_COVERAGE = 0.90
MAX_BYTES = 4_194_304


def _get_json(url, *, timeout=30):
    request = Request(url, headers={
        "User-Agent": "Spreadwerk-Research/1.0",
        "Accept": "application/json",
    })
    with urlopen(request, timeout=timeout) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Börsenantwort ist zu groß.")
    return json.loads(raw)


def _date(timestamp):
    return datetime.fromtimestamp(timestamp / 1000, UTC).date().isoformat()


def _parse_bars(rows):
    bars = []
    for row in rows or ():
        try:
            start, open_, high, low, close, volume = (
                int(row[0]), float(row[1]), float(row[2]), float(row[3]),
                float(row[4]), float(row[5]),
            )
            if not all(math.isfinite(value) and value > 0
                       for value in (open_, high, low, close)):
                continue
            if not math.isfinite(volume) or volume < 0:
                continue
            bars.append(Bar(start, start + DAY_MS, open_, high, low, close, volume))
        except (IndexError, TypeError, ValueError, OverflowError):
            continue
    by_start = {bar.start: bar for bar in bars}
    return [by_start[start] for start in sorted(by_start)]


def _parse_funding(rows):
    points = []
    for row in rows or ():
        try:
            timestamp = int(row["fundingTime"])
            rate = float(row["fundingRate"])
            mark = float(row.get("markPrice") or 0)
            if not math.isfinite(rate) or abs(rate) > 0.05:
                continue
            if mark and (not math.isfinite(mark) or mark <= 0):
                continue
            points.append({"ts": timestamp, "rate": rate, "mark": mark})
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    by_ts = {point["ts"]: point for point in points}
    return [by_ts[timestamp] for timestamp in sorted(by_ts)]


def _fetch_klines(symbol, *, market="spot", start_ms, end_ms, fetch=_get_json):
    base = SPOT if market == "spot" else f"{FAPI}/fapi/v1"
    rows, cursor, limit = [], int(start_ms), 1500
    for _ in range(5):
        query = urlencode({
            "symbol": symbol, "interval": "1d", "startTime": cursor,
            "endTime": int(end_ms), "limit": limit,
        })
        page = fetch(f"{base}/klines?{query}")
        if not isinstance(page, list) or not page:
            break
        rows.extend(page)
        last = int(page[-1][0]) if isinstance(page[-1], (list, tuple)) else cursor
        cursor = last + DAY_MS
        if len(page) < limit or cursor >= end_ms:
            break
    return _parse_bars(rows)


def _fetch_funding(symbol, *, start_ms, end_ms, fetch=_get_json):
    rows, cursor, limit = [], int(start_ms), 1000
    for _ in range(8):
        query = urlencode({
            "symbol": symbol, "startTime": cursor,
            "endTime": int(end_ms), "limit": limit,
        })
        page = fetch(f"{FAPI}/fapi/v1/fundingRate?{query}")
        if not isinstance(page, list) or not page:
            break
        rows.extend(page)
        last = int(page[-1].get("fundingTime", cursor)) if isinstance(page[-1], dict) else cursor
        cursor = last + 1
        if len(page) < limit or cursor >= end_ms:
            break
    return _parse_funding(rows)


def _cache_path(data_dir, symbol):
    return Path(data_dir) / "global" / CACHE_DIR / f"{symbol}.json"


def _read_cache(path):
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if not isinstance(payload.get("spot"), list) or not isinstance(payload.get("perp"), list):
        return None
    if not isinstance(payload.get("funding"), list):
        return None
    return payload


def _fresh(payload, *, now=None):
    try:
        fetched = datetime.fromisoformat(str(payload.get("fetched_at")))
        if fetched.tzinfo is None:
            fetched = fetched.replace(tzinfo=UTC)
        return (now or datetime.now(UTC)) - fetched <= timedelta(seconds=CACHE_MAX_AGE)
    except (TypeError, ValueError):
        return False


def load_market(data_dir, symbol, *, refresh=False, fetch=_get_json,
                start_days=3 * 365, end_ms=None):
    """Load spot, perp and funding data, preferring a fresh local cache.

    A failed refresh falls back to stale cache and labels it ``fresh=False``;
    it never forward-fills a missing price or invents a funding print.
    """
    path = _cache_path(data_dir, symbol)
    cached = _read_cache(path)
    if cached and not refresh and _fresh(cached):
        return {**cached, "fresh": True, "cache": "hit"}
    end_ms = int(end_ms or time() * 1000)
    start_ms = end_ms - int(start_days * DAY_MS)
    try:
        spot = _fetch_klines(symbol, market="spot", start_ms=start_ms,
                             end_ms=end_ms, fetch=fetch)
        perp = _fetch_klines(symbol, market="perp", start_ms=start_ms,
                             end_ms=end_ms, fetch=fetch)
        funding = _fetch_funding(symbol, start_ms=start_ms, end_ms=end_ms,
                                 fetch=fetch)
        if not spot or not perp or not funding:
            raise ValueError("unvollständige Börsendaten")
        payload = {
            "source": "Binance USDⓈ-M funding + spot/perp daily klines",
            "symbol": symbol,
            "fetched_at": datetime.now(UTC).isoformat(),
            "spot": [[bar.start, bar.open, bar.high, bar.low, bar.close, bar.volume]
                     for bar in spot],
            "perp": [[bar.start, bar.open, bar.high, bar.low, bar.close, bar.volume]
                     for bar in perp],
            "funding": [[point["ts"], point["rate"], point["mark"]]
                        for point in funding],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = path.with_suffix(".tmp")
        pending.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        pending.replace(path)
        return {**payload, "fresh": True, "cache": "miss"}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        if cached:
            return {**cached, "fresh": False, "cache": "stale",
                    "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
        raise


def _bars_from_cache(payload, key):
    return _parse_bars(payload.get(key) or ())


def _funding_from_cache(payload):
    return _parse_funding([
        {"fundingTime": row[0], "fundingRate": row[1], "markPrice": row[2]}
        for row in payload.get("funding") or ()
        if isinstance(row, (list, tuple)) and len(row) >= 3
    ])


def _daily_funding(points):
    daily = {}
    for point in points:
        day = _date(point["ts"])
        daily[day] = daily.get(day, 0.0) + point["rate"]
    return daily


def _metrics(trades):
    if not trades:
        return {"trades": 0, "total_pct": None, "mean_net_pct": None,
                "hit_rate": None, "max_drawdown_pct": None,
                "worst_trade_pct": None}
    equity, peak, drawdown = 1.0, 1.0, 0.0
    for trade in trades:
        equity *= 1 + trade["net_pct"] / 100
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak if peak else 0)
    return {
        "trades": len(trades),
        "total_pct": round((equity - 1) * 100, 4),
        "mean_net_pct": round(sum(item["net_pct"] for item in trades) / len(trades), 4),
        "hit_rate": round(sum(1 for item in trades if item["net_pct"] > 0) / len(trades), 4),
        "max_drawdown_pct": round(drawdown * 100, 4),
        "worst_trade_pct": round(min(item["net_pct"] for item in trades), 4),
    }


def evaluate_market(spot_bars, perp_bars, funding, *, costs_bps=DEFAULT_COSTS_BPS,
                    spot_costs_bps=None, perp_costs_bps=None,
                    hold_days=DEFAULT_HOLD_DAYS, lookback_days=DEFAULT_LOOKBACK_DAYS,
                    entry_bps=DEFAULT_ENTRY_BPS, min_trades=DEFAULT_MIN_TRADES,
                    holdout_share=HOLDOUT_SHARE):
    """Evaluate one delta-neutral carry policy on aligned daily bars.

    ``spot_costs_bps`` and ``perp_costs_bps`` override the symmetric
    ``costs_bps`` so a measured maker scenario can price the two venues
    differently.  The four fee legs remain explicit.
    """
    if hold_days < 1 or lookback_days < 1 or min_trades < 1:
        raise ValueError("Haltedauer, Lookback und Mindesttrades müssen positiv sein.")
    spot_fee = costs_bps if spot_costs_bps is None else spot_costs_bps
    perp_fee = costs_bps if perp_costs_bps is None else perp_costs_bps
    spot_by_day = {_date(bar.start): bar for bar in spot_bars}
    perp_by_day = {_date(bar.start): bar for bar in perp_bars}
    days = sorted(set(spot_by_day) & set(perp_by_day))
    if len(days) < max(60, lookback_days + hold_days + 2):
        return {"status": "insufficient_data", "days": len(days),
                "trades": [], "candidate": False,
                "promotion_allowed": False}
    funding_daily = _daily_funding(funding)
    rates = [funding_daily.get(day, 0.0) for day in days]
    threshold = entry_bps / 10_000
    fee_pct = 2 * (spot_fee + perp_fee) / 100
    trades = []
    index = lookback_days - 1
    while index < len(days) - 1:
        average = sum(rates[index - lookback_days + 1:index + 1]) / lookback_days
        if average < threshold:
            index += 1
            continue
        entry_index = index + 1
        exit_index = min(entry_index + hold_days, len(days) - 1)
        if exit_index <= entry_index:
            break
        entry_day, exit_day = days[entry_index], days[exit_index]
        spot_entry = spot_by_day[entry_day].open
        perp_entry = perp_by_day[entry_day].open
        spot_exit = spot_by_day[exit_day].open
        perp_exit = perp_by_day[exit_day].open
        entry_ts = spot_by_day[entry_day].start
        exit_ts = spot_by_day[exit_day].start
        funding_events = [
            point for point in funding
            if entry_ts < point["ts"] < exit_ts
        ]
        funding_pct = sum(
            point["rate"] * (point["mark"] or perp_entry) / spot_entry
            for point in funding_events
        ) * 100
        basis_pct = ((spot_exit - spot_entry) - (perp_exit - perp_entry)) / spot_entry * 100
        net_pct = funding_pct + basis_pct - fee_pct
        trades.append({
            "entry": entry_day, "exit": exit_day, "days": hold_days,
            "entry_index": entry_index, "funding_events": len(funding_events),
            "funding_rate_sum": round(sum(point["rate"] for point in funding_events), 8),
            "funding_pct": round(funding_pct, 5),
            "basis_pct": round(basis_pct, 5),
            "fees_pct": round(fee_pct, 5),
            "net_pct": round(net_pct, 5),
        })
        index = exit_index

    full = _metrics(trades)
    cut_index = int(len(days) * (1 - holdout_share))
    cut_day = days[cut_index]
    selection_trades = [trade for trade in trades if trade["entry"] < cut_day]
    holdout_trades = [trade for trade in trades if trade["entry"] >= cut_day]
    selection = _metrics(selection_trades)
    holdout = _metrics(holdout_trades)
    funding_positive = (
        sum(1 for trade in trades if trade["funding_pct"] > 0) / len(trades)
        if trades else None
    )
    funding_coverage = sum(1 for day in days if day in funding_daily) / len(days)
    candidate = bool(
        trades and full["trades"] >= min_trades
        and selection["trades"] >= 2 and holdout["trades"] >= 2
        and full["mean_net_pct"] > 0 and selection["mean_net_pct"] > 0
        and holdout["mean_net_pct"] > 0
        and funding_coverage >= MIN_FUNDING_COVERAGE
    )
    return {
        "status": "measured",
        "days": len(days),
        "first": days[0], "last": days[-1],
        "funding_days": len(funding_daily),
        "funding_coverage": round(funding_coverage, 4),
        "costs_bps_per_leg_side": round((spot_fee + perp_fee) / 2, 4),
        "spot_costs_bps": spot_fee, "perp_costs_bps": perp_fee,
        "hold_days": hold_days, "lookback_days": lookback_days,
        "entry_bps_per_8h": entry_bps,
        "full": full, "selection": selection, "holdout": holdout,
        "holdout_start": cut_day,
        "funding_positive_share": round(funding_positive, 4) if funding_positive is not None else None,
        "candidate": candidate,
        "promotion_allowed": False,
        "trades": trades,
    }


def review(data_dir, symbols=SYMBOLS, *, refresh=False, fetch=_get_json,
           allow_fetch=True, costs_bps=DEFAULT_COSTS_BPS,
           spot_costs_bps=None, perp_costs_bps=None,
           hold_days=DEFAULT_HOLD_DAYS, lookback_days=DEFAULT_LOOKBACK_DAYS,
           entry_bps=DEFAULT_ENTRY_BPS, min_trades=DEFAULT_MIN_TRADES):
    """Run the carry policy on every available liquid USDⓈ-M market.

    ``allow_fetch=False`` lets the autopilot reuse the cache without turning a
    cold cache into a slow network job.  The standalone report keeps fetching.
    """
    data_dir = Path(data_dir)
    if not allow_fetch:
        def fetch(_url):
            raise OSError("cache only")
    results, errors = [], {}
    for symbol in symbols:
        try:
            loaded = load_market(data_dir, symbol, refresh=refresh, fetch=fetch)
            spot, perp = _bars_from_cache(loaded, "spot"), _bars_from_cache(loaded, "perp")
            points = _funding_from_cache(loaded)
            result = evaluate_market(
                spot, perp, points, costs_bps=costs_bps,
                spot_costs_bps=spot_costs_bps, perp_costs_bps=perp_costs_bps,
                hold_days=hold_days, lookback_days=lookback_days,
                entry_bps=entry_bps, min_trades=min_trades,
            )
            gross = evaluate_market(
                spot, perp, points, costs_bps=0.0,
                spot_costs_bps=0.0, perp_costs_bps=0.0,
                hold_days=hold_days, lookback_days=lookback_days,
                entry_bps=entry_bps, min_trades=min_trades,
            )
            gross_mean = (gross.get("full") or {}).get("mean_net_pct")
            result["gross"] = gross.get("full")
            result["gross_full_mean_net_pct"] = gross_mean
            result["cost_headroom_bps_per_leg_side"] = (
                round(gross_mean * 100 / 4, 4)
                if isinstance(gross_mean, (int, float)) and gross_mean > 0 else 0.0
            )
            result.update({
                "symbol": symbol,
                "source": loaded.get("source"),
                "fetched_at": loaded.get("fetched_at"),
                "fresh": bool(loaded.get("fresh")),
                "cache": loaded.get("cache"),
            })
            if not result["fresh"]:
                # Stale cache remains visible research history, but it cannot
                # produce a new candidate or an order-like status.
                result["candidate"] = False
                result["promotion_allowed"] = False
            results.append(result)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            errors[symbol] = f"{type(exc).__name__}: {str(exc)[:180]}"
    measured = [result for result in results if result.get("status") == "measured"]
    candidates = [result["symbol"] for result in measured if result.get("candidate")]
    return {
        "status": "measured" if measured else "insufficient_data",
        "mode": "PAPER_ONLY",
        "source": "Binance USDⓈ-M funding + spot/perp daily klines",
        "parameters": {
            "costs_bps_per_leg_side": round((
                (costs_bps if spot_costs_bps is None else spot_costs_bps)
                + (costs_bps if perp_costs_bps is None else perp_costs_bps)) / 2, 4),
            "spot_costs_bps": costs_bps if spot_costs_bps is None else spot_costs_bps,
            "perp_costs_bps": costs_bps if perp_costs_bps is None else perp_costs_bps,
            "hold_days": hold_days, "lookback_days": lookback_days,
            "entry_bps_per_8h": entry_bps, "min_trades": min_trades,
        },
        "symbols": list(symbols),
        "measured": len(measured),
        "candidates": candidates,
        "candidate_count": len(candidates),
        "promotion_allowed": False,
        "orders": 0,
        "errors": errors,
        "results": results,
        "note": ("Delta-neutral research only: long spot, short perpetual. "
                 "Funding, basis change and four fee legs are included. "
                 "No borrow, margin, liquidation or exchange-key path is modeled, "
                 "and no result grants an order."),
    }
