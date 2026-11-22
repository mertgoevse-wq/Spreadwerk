"""Cross-sectional funding carry: long the low-funding coin, short the high one.

Both coins are traded as separate delta-neutral cash-and-carry positions:
long spot + short perpetual for the high-funding leg, and short spot + long
perpetual for the low-funding leg.  The spot short pays a borrow fee.  That
keeps the portfolio delta-neutral per coin while the net funding exposure is
short the highest and long the lowest rate.

Signals use only funding prints available at the UTC close; entry and exit are
at the next daily open.  The same four fee legs per coin, the same untouched
holdout share and the same data-quality boundary as the single-market test
apply.  No result grants an order.
"""
from __future__ import annotations

from pathlib import Path

from funding_carry import (
    DEFAULT_COSTS_BPS, DEFAULT_ENTRY_BPS, DEFAULT_HOLD_DAYS,
    DEFAULT_LOOKBACK_DAYS, DEFAULT_MIN_TRADES, HOLDOUT_SHARE,
    MIN_FUNDING_COVERAGE, SYMBOLS, _bars_from_cache, _daily_funding, _date,
    _funding_from_cache, _metrics, load_market,
)

DEFAULT_BORROW_BPS_ANNUAL = 100.0
MIN_MARKETS = 3


def _frame(symbol, loaded):
    spot = {_date(bar.start): bar for bar in _bars_from_cache(loaded, "spot")}
    perp = {_date(bar.start): bar for bar in _bars_from_cache(loaded, "perp")}
    points = _funding_from_cache(loaded)
    return {
        "symbol": symbol,
        "spot": spot,
        "perp": perp,
        "days": sorted(set(spot) & set(perp)),
        "funding": _daily_funding(points),
        "funding_points": points,
        "fresh": bool(loaded.get("fresh")),
    }


def _funding_pct(frame, entry_day, exit_day, direction):
    """Funding received by a short perp (direction=1) or a long perp (-1)."""
    entry = frame["spot"][entry_day]
    perp_entry = frame["perp"][entry_day].open
    events = [point for point in frame["funding_points"]
              if entry.start < point["ts"] < frame["spot"][exit_day].start]
    paid = sum(point["rate"] * (point["mark"] or perp_entry) / entry.open
               for point in events)
    return direction * paid * 100


def _basis_pct(frame, entry_day, exit_day, inverse=False):
    spot_entry = frame["spot"][entry_day].open
    perp_entry = frame["perp"][entry_day].open
    spot_exit = frame["spot"][exit_day].open
    perp_exit = frame["perp"][exit_day].open
    basis = ((spot_exit - spot_entry) - (perp_exit - perp_entry)) / spot_entry * 100
    return -basis if inverse else basis


def evaluate_cross_section(frames, *, costs_bps=DEFAULT_COSTS_BPS,
                           spot_costs_bps=None, perp_costs_bps=None,
                           hold_days=DEFAULT_HOLD_DAYS,
                           lookback_days=DEFAULT_LOOKBACK_DAYS,
                           entry_bps=DEFAULT_ENTRY_BPS,
                           min_trades=DEFAULT_MIN_TRADES,
                           borrow_bps_annual=DEFAULT_BORROW_BPS_ANNUAL,
                           holdout_share=HOLDOUT_SHARE):
    """Evaluate the cross-sectional carry on aligned multi-market daily bars."""
    frames = [frame for frame in frames if frame.get("days")]
    if len(frames) < MIN_MARKETS:
        return {"status": "insufficient_data", "markets": len(frames),
                "trades": [], "candidate": False, "promotion_allowed": False}
    if hold_days < 1 or lookback_days < 1 or min_trades < 1:
        raise ValueError("Haltedauer, Lookback und Mindesttrades müssen positiv sein.")
    spot_fee = costs_bps if spot_costs_bps is None else spot_costs_bps
    perp_fee = costs_bps if perp_costs_bps is None else perp_costs_bps
    common = sorted(set.intersection(*(set(frame["days"]) for frame in frames)))
    if len(common) < max(60, lookback_days + hold_days + 2):
        return {"status": "insufficient_data", "markets": len(frames),
                "days": len(common), "trades": [], "candidate": False,
                "promotion_allowed": False}

    coverage = {
        frame["symbol"]: sum(1 for day in common if day in frame["funding"])
        / len(common) for frame in frames
    }
    threshold = entry_bps / 10_000
    fee_pct = 4 * (spot_fee + perp_fee) / 100
    borrow_pct = borrow_bps_annual / 10_000 * (hold_days / 365) * 100
    trades = []
    index = lookback_days - 1
    while index < len(common) - 1:
        window = common[index - lookback_days + 1:index + 1]
        averages = {
            frame["symbol"]: sum(frame["funding"].get(day, 0.0) for day in window)
            / lookback_days for frame in frames
        }
        high = max(frames, key=lambda frame: averages[frame["symbol"]])
        low = min(frames, key=lambda frame: averages[frame["symbol"]])
        high_avg = averages[high["symbol"]]
        low_avg = averages[low["symbol"]]
        if high["symbol"] == low["symbol"] or high_avg < threshold or low_avg > 0.0:
            index += 1
            continue
        entry_index = index + 1
        exit_index = min(entry_index + hold_days, len(common) - 1)
        if exit_index <= entry_index:
            break
        entry_day, exit_day = common[entry_index], common[exit_index]
        funding_pct = (_funding_pct(high, entry_day, exit_day, 1)
                       + _funding_pct(low, entry_day, exit_day, -1))
        basis_pct = (_basis_pct(high, entry_day, exit_day)
                     + _basis_pct(low, entry_day, exit_day, inverse=True))
        net_pct = funding_pct + basis_pct - fee_pct - borrow_pct
        trades.append({
            "entry": entry_day, "exit": exit_day, "days": hold_days,
            "entry_index": entry_index,
            "high": high["symbol"], "low": low["symbol"],
            "high_funding_avg": round(high_avg, 8),
            "low_funding_avg": round(low_avg, 8),
            "funding_pct": round(funding_pct, 5),
            "basis_pct": round(basis_pct, 5),
            "fees_pct": round(fee_pct, 5),
            "borrow_pct": round(borrow_pct, 5),
            "net_pct": round(net_pct, 5),
        })
        index = exit_index

    full = _metrics(trades)
    cut_day = common[int(len(common) * (1 - holdout_share))]
    selection = _metrics([trade for trade in trades if trade["entry"] < cut_day])
    holdout = _metrics([trade for trade in trades if trade["entry"] >= cut_day])
    quality_ok = all(value >= MIN_FUNDING_COVERAGE for value in coverage.values())
    candidate = bool(
        trades and full["trades"] >= min_trades
        and selection["trades"] >= 2 and holdout["trades"] >= 2
        and full["mean_net_pct"] > 0 and selection["mean_net_pct"] > 0
        and holdout["mean_net_pct"] > 0 and quality_ok
    )
    return {
        "status": "measured",
        "markets": len(frames), "days": len(common),
        "first": common[0], "last": common[-1],
        "holdout_start": cut_day,
        "funding_coverage": round(min(coverage.values()), 4),
        "coverage": {symbol: round(value, 4) for symbol, value in coverage.items()},
        "costs_bps_per_leg_side": round((spot_fee + perp_fee) / 2, 4),
        "spot_costs_bps": spot_fee, "perp_costs_bps": perp_fee,
        "borrow_bps_annual": borrow_bps_annual,
        "hold_days": hold_days, "lookback_days": lookback_days,
        "entry_bps_per_8h": entry_bps,
        "full": full, "selection": selection, "holdout": holdout,
        "candidate": candidate,
        "promotion_allowed": False,
        "trades": trades,
    }


def review_cross_section(data_dir, symbols=SYMBOLS, *, refresh=False,
                         fetch=None, allow_fetch=True, **parameters):
    """Load the public funding markets and run the cross-sectional test.

    ``allow_fetch=False`` is for the research gates: they reuse the funding
    cache written by the single-market gate instead of issuing five more
    network requests when the cache is cold.
    """
    data_dir = Path(data_dir)
    if not allow_fetch:
        def fetch(_url):
            raise OSError("cache only")
    frames, errors, stale = [], {}, []
    for symbol in symbols:
        try:
            kwargs = {"refresh": refresh}
            if fetch is not None:
                kwargs["fetch"] = fetch
            loaded = load_market(data_dir, symbol, **kwargs)
            frame = _frame(symbol, loaded)
            if not frame["days"] or not frame["funding_points"]:
                raise ValueError("keine ausgerichteten Tages- oder Fundingdaten")
            frames.append(frame)
            if not frame["fresh"]:
                stale.append(symbol)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            errors[symbol] = f"{type(exc).__name__}: {str(exc)[:180]}"
    result = evaluate_cross_section(frames, **parameters)
    result.update({
        "mode": "PAPER_ONLY",
        "source": "Binance USDⓈ-M funding + spot/perp daily klines",
        "symbols": [frame["symbol"] for frame in frames],
        "stale": stale,
        "fresh": not stale,
        "errors": errors,
        "orders": 0,
        "note": ("Long the lowest-funding and short the highest-funding coin, "
                 "each leg delta-neutral via spot/perp. Four fee legs per coin "
                 "plus spot-borrow cost. No result grants an order."),
    })
    if stale:
        result["candidate"] = False
        result["promotion_allowed"] = False
    result["candidate_count"] = 1 if result.get("candidate") else 0
    result["candidates"] = ["cross_section_funding"] if result.get("candidate") else []
    return result