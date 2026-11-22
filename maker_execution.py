"""Conservative passive-fill evidence for the funding-carry legs.

The model is deliberately pessimistic: an order is placed at the current
touch, the whole displayed size ahead of it is treated as queue, and a fill
requires the level to clear or the displayed queue in front of us to be fully
consumed.  A mere touch is not a fill.  Filled orders pay an adverse-selection
penalty and a maker fee.  Snapshots are local timestamped top-of-book rows;
the collector never invents history that the exchange does not publish.
"""
from __future__ import annotations

import json
from pathlib import Path
from statistics import median

DEFAULT_MAKER_FEE_SPOT_BPS = 10.0
DEFAULT_MAKER_FEE_PERP_BPS = 2.0
DEFAULT_MAX_LEG_BPS = 5.0
DEFAULT_QUEUE_SHARE = 1.0
DEFAULT_ADVERSE_BPS = 1.0
DEFAULT_MAX_WAIT_S = 300
DEFAULT_MAX_PAIR_SKEW_MS = 500
MIN_SNAPSHOTS = 20
BOOK_DIR = "orderbook"


def parse_snapshots(rows):
    """Parse and deduplicate timestamped top-of-book rows."""
    clean = {}
    for row in rows or ():
        try:
            ts = int(row["ts"])
            bid, ask = float(row["bid"]), float(row["ask"])
            bid_size, ask_size = float(row["bid_size"]), float(row["ask_size"])
            if ts < 0 or not all(value > 0 for value in
                                 (bid, ask, bid_size, ask_size)):
                continue
            if ask < bid:
                continue
            item = {"ts": ts, "bid": bid, "ask": ask,
                    "bid_size": bid_size, "ask_size": ask_size}
            for key in ("pair_ts", "leg_ts", "leg_sent_ts", "skew_ms", "pair_id"):
                if key in row and row[key] is not None:
                    item[key] = row[key]
            clean[ts] = item
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return [clean[ts] for ts in sorted(clean)]


def _percentile(values, share):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(len(ordered) * share) - 1))
    return ordered[index]


def pair_snapshots(spot, perp, *, max_skew_ms=DEFAULT_MAX_PAIR_SKEW_MS):
    """Pair spot and perp top-of-book rows that describe the same moment.

    New captures carry a shared ``pair_id``/``pair_ts``.  Older rows only have
    their own receive timestamp, so the fallback matches each spot row to the
    nearest unused perp row inside the skew budget.  A pair beyond the budget
    is reported, not silently accepted as simultaneous.
    """
    spot, perp = parse_snapshots(spot), parse_snapshots(perp)
    if not spot or not perp:
        return [], {"pairs": 0, "median_skew_ms": None, "p95_skew_ms": None,
                    "max_skew_ms": None, "max_allowed_ms": max_skew_ms,
                    "coverage": 0.0, "outliers": 0, "same_moment": False}

    pairs = []
    outliers = 0
    by_id = {}
    for row in spot:
        key = row.get("pair_id") or row.get("pair_ts")
        if key is not None:
            by_id.setdefault(("spot", key), row)
    for row in perp:
        key = row.get("pair_id") or row.get("pair_ts")
        if key is not None:
            by_id.setdefault(("perp", key), row)
    for key in sorted({key for side, key in by_id if side == "spot"}
                      & {key for side, key in by_id if side == "perp"}):
        first, second = by_id[("spot", key)], by_id[("perp", key)]
        skew = second.get("skew_ms")
        if not isinstance(skew, (int, float)):
            skew = abs(int(second.get("leg_ts", second["ts"]))
                       - int(first.get("leg_ts", first["ts"])))
        skew = float(max(0.0, skew))
        if skew > max_skew_ms:
            outliers += 1
            continue
        pairs.append((first, second, skew))

    if not pairs and not by_id:
        index = 0
        for first in spot:
            while (index < len(perp)
                   and perp[index]["ts"] < first["ts"] - max_skew_ms):
                index += 1
            candidates = []
            cursor = index
            while cursor < len(perp) and perp[cursor]["ts"] <= first["ts"] + max_skew_ms:
                candidates.append((abs(perp[cursor]["ts"] - first["ts"]), cursor))
                cursor += 1
            if not candidates:
                continue
            skew, chosen = min(candidates)
            if skew <= max_skew_ms:
                pairs.append((first, perp[chosen], float(skew)))
                index = chosen + 1
            else:
                outliers += 1

    skews = [skew for _, _, skew in pairs]
    coverage = len(pairs) / max(len(spot), len(perp))
    p95 = _percentile(skews, 0.95)
    return pairs, {
        "pairs": len(pairs),
        "median_skew_ms": round(median(skews), 1) if skews else None,
        "p95_skew_ms": round(p95, 1) if p95 is not None else None,
        "max_skew_ms": round(max(skews), 1) if skews else None,
        "max_allowed_ms": max_skew_ms,
        "coverage": round(coverage, 4),
        "outliers": outliers,
        "same_moment": bool(pairs) and coverage >= 0.8 and (p95 or 0) <= max_skew_ms,
    }


def snapshot_path(data_dir, symbol, market):
    return Path(data_dir) / "global" / BOOK_DIR / f"{symbol}-{market}.jsonl"


def load_snapshots(data_dir, symbol, market):
    path = snapshot_path(data_dir, symbol, market)
    try:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()]
    except (OSError, ValueError):
        return []
    return parse_snapshots(rows)


def spread_bps(snapshot):
    mid = (snapshot["bid"] + snapshot["ask"]) / 2
    return (snapshot["ask"] - snapshot["bid"]) / mid * 10_000 if mid else 0.0


def simulate_fill(snapshots, side, *, queue_share=DEFAULT_QUEUE_SHARE,
                  max_wait_s=DEFAULT_MAX_WAIT_S,
                  adverse_bps=DEFAULT_ADVERSE_BPS):
    """Place one passive order at the touch and require a conservative fill."""
    if side not in ("buy", "sell"):
        raise ValueError("side muss 'buy' oder 'sell' sein.")
    snapshots = parse_snapshots(snapshots)
    if not snapshots:
        return {"filled": False, "reason": "no_snapshots", "waited_s": None}
    first = snapshots[0]
    buy = side == "buy"
    limit = first["bid"] if buy else first["ask"]
    size = first["bid_size"] if buy else first["ask_size"]
    queue_ahead = size * max(0.0, min(1.0, queue_share))
    for snapshot in snapshots[1:]:
        waited = (snapshot["ts"] - first["ts"]) / 1000
        if waited > max_wait_s:
            break
        if buy:
            cleared = snapshot["bid"] < limit or snapshot["ask"] < limit
            at_limit = snapshot["bid"] == limit
            consumed = first["bid_size"] - snapshot["bid_size"]
        else:
            cleared = snapshot["ask"] > limit or snapshot["bid"] > limit
            at_limit = snapshot["ask"] == limit
            consumed = first["ask_size"] - snapshot["ask_size"]
        queue_hit = at_limit and (consumed >= queue_ahead if queue_ahead > 0
                                  else consumed > 0)
        if not cleared and not queue_hit:
            continue
        fill = limit * (1 - adverse_bps / 10_000 if buy
                        else 1 + adverse_bps / 10_000)
        return {
            "filled": True, "side": side, "fill_ts": snapshot["ts"],
            "fill_price": round(fill, 10), "limit_price": limit,
            "waited_s": round(waited, 3), "queue_ahead": round(queue_ahead, 6),
            "reason": "through" if cleared else "queue_consumed",
            "adverse_bps": adverse_bps,
        }
    return {"filled": False, "side": side, "reason": "no_fill",
            "waited_s": max_wait_s, "queue_ahead": round(queue_ahead, 6)}


def measure_snapshots(snapshots, *, queue_share=DEFAULT_QUEUE_SHARE,
                      max_wait_s=DEFAULT_MAX_WAIT_S,
                      adverse_bps=DEFAULT_ADVERSE_BPS):
    """Summarize spreads and passive fill rates over a snapshot sample."""
    snapshots = parse_snapshots(snapshots)
    if len(snapshots) < 2:
        return None
    spreads = [spread_bps(snapshot) for snapshot in snapshots]
    sample = snapshots[:200]
    fills, waits = [], []
    for index in range(len(sample) - 1):
        for side in ("buy", "sell"):
            result = simulate_fill(sample[index:], side, queue_share=queue_share,
                                   max_wait_s=max_wait_s, adverse_bps=adverse_bps)
            fills.append(bool(result["filled"]))
            if result["filled"] and result["waited_s"] is not None:
                waits.append(result["waited_s"])
    spread = median(spreads)
    return {
        "snapshots": len(snapshots),
        "span_s": round((snapshots[-1]["ts"] - snapshots[0]["ts"]) / 1000, 1),
        "median_spread_bps": round(spread, 4),
        "adverse_bps": round(max(adverse_bps, spread / 2), 4),
        "fill_rate": round(sum(fills) / len(fills), 4) if fills else None,
        "median_wait_s": round(median(waits), 1) if waits else None,
        "queue_share": queue_share,
        "max_wait_s": max_wait_s,
    }


def review(data_dir, symbols, *, maker_fee_spot_bps=DEFAULT_MAKER_FEE_SPOT_BPS,
           maker_fee_perp_bps=DEFAULT_MAKER_FEE_PERP_BPS,
           max_leg_bps=DEFAULT_MAX_LEG_BPS, queue_share=DEFAULT_QUEUE_SHARE,
           max_wait_s=DEFAULT_MAX_WAIT_S, adverse_bps=DEFAULT_ADVERSE_BPS,
           max_pair_skew_ms=DEFAULT_MAX_PAIR_SKEW_MS,
           min_snapshots=MIN_SNAPSHOTS):
    """Measure both legs from local snapshots and test the per-leg budget."""
    rows, errors = [], {}
    for symbol in symbols:
        spot = load_snapshots(data_dir, symbol, "spot")
        perp = load_snapshots(data_dir, symbol, "perp")
        if len(spot) < min_snapshots or len(perp) < min_snapshots:
            errors[symbol] = (f"zu wenige Snapshots: spot={len(spot)}, "
                              f"perp={len(perp)}, mindestens {min_snapshots}")
            continue
        spot_stats = measure_snapshots(spot, queue_share=queue_share,
                                       max_wait_s=max_wait_s, adverse_bps=adverse_bps)
        perp_stats = measure_snapshots(perp, queue_share=queue_share,
                                       max_wait_s=max_wait_s, adverse_bps=adverse_bps)
        if not spot_stats or not perp_stats:
            errors[symbol] = "Snapshots konnten nicht ausgewertet werden"
            continue
        pairs, alignment = pair_snapshots(spot, perp, max_skew_ms=max_pair_skew_ms)
        spot_cost = maker_fee_spot_bps + spot_stats["adverse_bps"]
        perp_cost = maker_fee_perp_bps + perp_stats["adverse_bps"]
        rows.append({
            "symbol": symbol,
            "spot": spot_stats, "perp": perp_stats,
            "alignment": alignment,
            "aligned_pairs": len(pairs),
            "spot_cost_bps": round(spot_cost, 4),
            "perp_cost_bps": round(perp_cost, 4),
            "within_budget": bool(spot_cost <= max_leg_bps
                                  and perp_cost <= max_leg_bps
                                  and alignment["same_moment"]),
        })
    measured = [row for row in rows if row["within_budget"]]
    alignments = [row["alignment"] for row in rows]
    return {
        "status": "measured" if rows else "insufficient_data",
        "mode": "PAPER_ONLY",
        "source": "lokale zeitgestempelte Binance-Top-of-Book-Snapshots",
        "alignment": {
            "max_allowed_ms": max_pair_skew_ms,
            "pairs": sum(item["pairs"] for item in alignments),
            "worst_p95_ms": max((item["p95_skew_ms"] or 0) for item in alignments)
            if alignments else None,
            "outliers": sum(item.get("outliers", 0) for item in alignments),
            "same_moment": bool(alignments) and all(item["same_moment"] for item in alignments),
        },
        "parameters": {
            "maker_fee_spot_bps": maker_fee_spot_bps,
            "maker_fee_perp_bps": maker_fee_perp_bps,
            "max_leg_bps": max_leg_bps, "queue_share": queue_share,
            "max_wait_s": max_wait_s, "adverse_bps": adverse_bps,
            "max_pair_skew_ms": max_pair_skew_ms,
        },
        "measured": len(rows),
        "within_budget": len(measured),
        "legs_within_5bp": bool(rows) and len(measured) == len(rows),
        "carry_costs": ({"spot_costs_bps": max(row["spot_cost_bps"] for row in rows),
                         "perp_costs_bps": max(row["perp_cost_bps"] for row in rows)}
                        if rows else None),
        "promotion_allowed": False,
        "orders": 0,
        "errors": errors,
        "results": rows,
        "note": ("Passive order at the touch, full displayed size as queue, "
                 "fill only after the level clears or the queue is consumed, "
                 "plus adverse-selection and maker fees. Spot and perp rows must "
                 "be paired within the same-moment budget. No historical fill is "
                 "invented and no result grants an order."),
    }