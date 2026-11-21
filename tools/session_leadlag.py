"""Does yesterday's US close predict today's Europe/Asia open?

This is the only genuinely new information source in the roadmap: a session
that closes before another one opens.  The test is deliberately narrow and
causal:

* predictor for a European or Asian bar is the S&P 500 return of the last US
  bar whose date is strictly earlier (its close is known before that open),
* target is the overnight gap of the local market, not its full-day return,
* BTC's previous close predicts the next altcoin bar,
* a linear fit is trained on the first 60 % and scored on the last 40 %.

No result is an order.  A correlation after one split is a hint, not an edge.
"""
from __future__ import annotations

import argparse
import json
import sys
from bisect import bisect_left
from math import atanh, sqrt
from pathlib import Path
from statistics import NormalDist, fmean

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from execution_reality import execution_costs  # noqa: E402
from global_markets import BY_SYMBOL, WorldMarkets  # noqa: E402
from probability import benjamini_hochberg  # noqa: E402

TRAIN_SHARE = 0.60
MIN_SAMPLES = 200
ALPHA = 0.10


def _returns(bars):
    return {bars[index].start: bars[index].close / bars[index - 1].close - 1
            for index in range(1, len(bars)) if bars[index - 1].close > 0}


def _gaps(bars):
    return {bars[index].start: bars[index].open / bars[index - 1].close - 1
            for index in range(1, len(bars)) if bars[index - 1].close > 0}


def _intraday(bars):
    return {bars[index].start: bars[index].close / bars[index].open - 1
            for index in range(1, len(bars)) if bars[index].open > 0}


def _previous(starts, day):
    index = bisect_left(starts, day) - 1
    return starts[index] if index >= 0 else None


def align(target_bars, predictor_bars, *, target="gap"):
    """Pair each target bar with the predictor bar strictly before its date.

    ``gap`` is information but not directly tradable: it happens at the open.
    ``intraday`` (open to close) is the part an order at the open can earn.
    """
    values = {"gap": _gaps, "intraday": _intraday}.get(target, _returns)
    target_returns = values(target_bars)
    predictor = _returns(predictor_bars)
    starts = sorted(predictor)
    pairs = []
    for day in sorted(target_returns):
        previous = _previous(starts, day)
        if previous is not None and previous in predictor:
            pairs.append((target_returns[day], predictor[previous]))
    return pairs


def _pearson(pairs):
    if len(pairs) < 3:
        return None
    left = [row[0] for row in pairs]
    right = [row[1] for row in pairs]
    mean_left, mean_right = fmean(left), fmean(right)
    covariance = sum((a - mean_left) * (b - mean_right) for a, b in pairs)
    deviation = sqrt(sum((a - mean_left) ** 2 for a in left)
                     * sum((b - mean_right) ** 2 for b in right))
    return covariance / deviation if deviation > 0 else None


def _p_value(correlation, samples):
    if correlation is None or samples < 4 or abs(correlation) >= 1:
        return 1.0
    z = atanh(correlation) * sqrt(samples - 3)
    return max(0.0, min(1.0, 2 * (1 - NormalDist().cdf(abs(z)))))


def evaluate(pairs, *, train_share=TRAIN_SHARE, cost_bps=0.0):
    if len(pairs) < MIN_SAMPLES:
        return None
    cut = max(60, int(len(pairs) * train_share))
    train, test = pairs[:cut], pairs[cut:]
    if len(train) < 60 or len(test) < 40:
        return None
    correlation = _pearson(train)
    if correlation is None:
        return None
    variance = fmean(value * value for value in (row[1] for row in train))
    beta = (fmean(row[0] * row[1] for row in train)
            - fmean(row[0] for row in train) * fmean(row[1] for row in train))
    beta = beta / variance if variance > 0 else 0.0
    hits = sum(1 for target, predictor in test
               if (target > 0) == (predictor > 0))
    signal = [target for target, predictor in test if predictor > 0]
    other = [target for target, predictor in test if predictor <= 0]
    effect = (fmean(signal) - fmean(other)) * 10_000 if signal and other else None
    return {
        "samples": len(pairs), "train": len(train), "test": len(test),
        "train_correlation": round(correlation, 4),
        "beta": round(beta, 4),
        "test_hit_rate": round(hits / len(test), 4),
        "test_correlation": round(_pearson(test) or 0.0, 4),
        "p_value": round(_p_value(correlation, len(train)), 6),
        "effect_bps": round(effect, 2) if effect is not None else None,
        "cost_bps": round(cost_bps, 2),
        "covers_cost": bool(effect is not None and effect > cost_bps),
    }


def run(world, data):
    spx = world.series("^GSPC")
    btc = world.series("BTC-USD")
    rows = []
    for symbol, (bars, _rules) in data.items():
        info = BY_SYMBOL.get(symbol)
        if info is None or symbol in {"^GSPC", "^NDX", "^DJI", "BTC-USD"}:
            continue
        if info.category in {"Aktien Europa", "Indizes"} and symbol not in {"^GSPC", "^NDX", "^DJI"}:
            predictor = spx
            kind = "US-Close → Europa/Asien"
        elif info.category == "Krypto":
            predictor = btc
            kind = "BTC-Close → Alt"
        else:
            continue
        costs = execution_costs(info, bars) if info else None
        round_trip = 2 * (costs.fee_bps + costs.slippage_bps) if costs else 0.0
        gap = evaluate(align(bars, predictor, target="gap"))
        intraday = evaluate(align(bars, predictor, target="intraday"), cost_bps=round_trip)
        if gap is None or intraday is None:
            continue
        rows.append({"symbol": symbol, "name": info.name, "category": info.category,
                     "kind": kind, "gap": gap, "intraday": intraday})
    p_values = [row["intraday"]["p_value"] for row in rows]
    correction = benjamini_hochberg(p_values, alpha=ALPHA)
    for index, row in enumerate(rows):
        result = row["intraday"]
        result["q_value"] = correction["q_values"][index]
        result["fdr_significant"] = index in correction["rejected"]
        result["passed"] = bool(result["fdr_significant"] and result["test_hit_rate"] >= 0.53
                               and result["test_correlation"] > 0 and result["covers_cost"])
    return rows, correction


def main():
    parser = argparse.ArgumentParser(description="Session-Lead-Lag: US-Close, BTC und die nächste Session")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    from cost_calibration import apply_to_execution
    apply_to_execution(args.data_dir)
    world = WorldMarkets(args.data_dir)
    data = world.dataset(min_bars=900)
    if args.limit:
        data = dict(list(data.items())[:args.limit])
    rows, correction = run(world, data)
    payload = {
        "mode": "PAPER_ONLY", "method": "kausale Session-Ausrichtung, 60/40-Split",
        "train_share": TRAIN_SHARE, "alpha": ALPHA,
        "tests": correction["tests"], "rejected": len(correction["rejected"]),
        "passed": [row["symbol"] for row in rows if row["intraday"]["passed"]],
        "rows": rows,
        "note": ("Der Prädiktor ist der letzte Schluss strikt vor dem Zielbar. "
                 "gap misst Information, intraday den handelbaren Teil ab Open. "
                 "Ein Treffer nach einem Split ist kein Echtgeldnachweis."),
    }
    out = args.data_dir / "backtests" / "session-leadlag.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    print(f"{len(rows)} Märkte · {len(payload['passed'])} nach FDR und Holdout bestanden")
    for row in sorted(rows, key=lambda item: item["intraday"]["test_hit_rate"],
                      reverse=True)[:12]:
        intraday = row["intraday"]
        print(f"  {row['name'][:22]:<23}{intraday['test_hit_rate']:>7.2%} intraday "
              f"· r {intraday['test_correlation']:+.3f} · q {intraday['q_value']:.2f} "
              f"· Gap {row['gap']['test_hit_rate']:.1%}")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
