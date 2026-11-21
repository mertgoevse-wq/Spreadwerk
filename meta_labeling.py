"""Meta-labeling cost gate for an existing primary signal.

The primary family decides *when* to look.  A second, much smaller model decides
whether that entry is worth the round trip at all.  Training uses triple-barrier
outcomes that are fully resolved before the test fold starts; features use only
bars up to the signal.  If there are too few resolved labels, the gate stays
open and the report says ``insufficient_evidence`` instead of inventing skill.

This is a research filter, not an order source.
"""
from __future__ import annotations

import argparse
import json
import sys
from math import exp, isfinite, log, sqrt
from pathlib import Path
from statistics import fmean, pstdev

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from model_features import BUY, HOLD  # noqa: E402
from strategies import SIGNALS  # noqa: E402
from strategy_validation import triple_barrier  # noqa: E402
from walk_forward import Costs, _windows, simulate  # noqa: E402

TARGET_BPS = 300.0
STOP_BPS = 150.0
MAX_BARS = 20
MIN_TRAIN = 16
MIN_CLASS = 4
MIN_FEATURES = 200
THRESHOLD = 0.55


def features(bars, index):
    """Causal features at the signal close; ``None`` during warm-up."""
    if index < MIN_FEATURES or index >= len(bars):
        return None
    closes = [bar.close for bar in bars[index - 60:index + 1]]
    if any(close <= 0 for close in closes) or bars[index].close <= 0:
        return None
    returns = [closes[pos] / closes[pos - 1] - 1 for pos in range(1, len(closes))]
    deviation = pstdev(returns)
    sma50 = fmean([bar.close for bar in bars[index - 49:index + 1]])
    sma200 = fmean([bar.close for bar in bars[index - 199:index + 1]])
    high60 = max(bar.high for bar in bars[index - 59:index + 1])
    volumes = [bar.volume for bar in bars[index - 19:index + 1]]
    average_volume = fmean(volumes) if volumes else 0.0
    gains = [max(0.0, value) for value in returns[-14:]]
    losses = [max(0.0, -value) for value in returns[-14:]]
    average_gain, average_loss = fmean(gains), fmean(losses)
    rsi = 100.0 if average_loss <= 0 else 100 - 100 / (1 + average_gain / average_loss)
    high20 = max(bar.high for bar in bars[index - 19:index + 1])
    recent = returns[-20:]
    longer = [closes[pos] / closes[pos - 1] - 1 for pos in range(1, len(closes))][-60:]
    short_vol = pstdev(recent) if len(recent) > 1 else 0.0
    long_vol = pstdev(longer) if len(longer) > 1 else 0.0
    return [
        deviation * sqrt(252),
        bars[index].close / sma50 - 1,
        bars[index].close / sma200 - 1,
        bars[index].close / high60 - 1 if high60 > 0 else 0.0,
        rsi / 100.0,
        bars[index].volume / average_volume if average_volume > 0 else 1.0,
        bars[index].close / bars[index - 5].close - 1,
        bars[index].close / high20 - 1 if high20 > 0 else 0.0,
        short_vol / long_vol if long_vol > 1e-12 else 1.0,
    ]


def barrier_label(bars, index, costs):
    """Net-of-cost outcome of the next-open entry; ``None`` if unresolved."""
    entry_index = index + 1
    last = entry_index + MAX_BARS
    if entry_index >= len(bars) or last >= len(bars):
        return None
    entry = bars[entry_index].open
    window = bars[entry_index + 1:last + 1]
    if entry <= 0 or len(window) < MAX_BARS:
        return None
    label, _held = triple_barrier(
        entry, [bar.high for bar in window], [bar.low for bar in window],
        [bar.close for bar in window], target_bps=TARGET_BPS,
        stop_bps=STOP_BPS, max_bars=MAX_BARS,
    )
    if label == "BUY":
        gross = TARGET_BPS / 10_000
    elif label == "SELL":
        gross = -STOP_BPS / 10_000
    else:
        gross = window[-1].close / entry - 1
    net = gross - 2 * (costs.fee_bps + costs.slippage_bps) / 10_000
    return 1 if net > 0 else 0


def training_samples(bars, signals, *, costs):
    """Only signals whose barrier has fully resolved can become labels."""
    rows = []
    for index, action in sorted(signals.items()):
        if action != BUY:
            continue
        vector = features(bars, index)
        label = barrier_label(bars, index, costs)
        if vector is not None and label is not None:
            resolved = index + MAX_BARS + 2
            rows.append({"index": index, "features": vector, "label": label,
                         "resolve": bars[resolved].start if resolved < len(bars) else None})
    return rows


def fit(rows, *, l2=0.5, epochs=500, learning_rate=0.15):
    """Small L2 logistic regression; deterministic and dependency-free."""
    if not rows:
        raise ValueError("Keine Trainingszeilen.")
    width = len(rows[0]["features"])
    means = [fmean(row["features"][col] for row in rows) for col in range(width)]
    scales = []
    for col in range(width):
        deviation = pstdev(row["features"][col] for row in rows)
        scales.append(deviation if deviation > 1e-9 else 1.0)
    weights = [0.0] * width
    positives = sum(row["label"] for row in rows)
    prior = min(0.99, max(0.01, positives / len(rows)))
    bias = log(prior / (1 - prior))

    def probability(values):
        score = bias + sum(weight * value for weight, value in zip(weights, values))
        score = max(-30.0, min(30.0, score))
        return 1 / (1 + exp(-score))

    for _ in range(epochs):
        grad_w = [0.0] * width
        grad_b = 0.0
        for row in rows:
            values = [(value - mean) / scale
                      for value, mean, scale in zip(row["features"], means, scales)]
            error = probability(values) - row["label"]
            grad_b += error
            for col, value in enumerate(values):
                grad_w[col] += error * value
        count = len(rows)
        bias -= learning_rate * grad_b / count
        for col in range(width):
            weights[col] -= learning_rate * (grad_w[col] / count + l2 * weights[col] / count)
    return {"weights": weights, "bias": bias, "means": means, "scales": scales,
            "samples": len(rows), "positives": positives}


def score(model, vector):
    values = [(value - mean) / scale
              for value, mean, scale in zip(vector, model["means"], model["scales"])]
    raw = model["bias"] + sum(weight * value for weight, value in zip(model["weights"], values))
    raw = max(-30.0, min(30.0, raw))
    return 1 / (1 + exp(-raw))


def walk_forward_gate(bars, family, *, folds=3, warmup=80, costs=None, threshold=THRESHOLD,
                      min_train=MIN_TRAIN, min_class=MIN_CLASS):
    """Compare the primary family with the same family behind the gate."""
    costs = costs or Costs(10, 5)
    if family not in SIGNALS:
        raise ValueError("Unbekannte Strategiefamilie.")
    signals = SIGNALS[family](bars)
    # The first window is training only; every later window is a real test.
    windows = _windows(len(bars), warmup, folds + 1)
    samples = training_samples(bars, signals, costs=costs)
    outcomes = []
    for first, last in windows[1:]:
        train = [row for row in samples if row["index"] + MAX_BARS + 2 < first]
        positives = sum(row["label"] for row in train)
        fold = {index: action for index, action in signals.items()
                if first <= index <= last}
        entry = {"status": "ok", "train_samples": len(train), "train_positives": positives,
                 "blocked": 0}
        if len(train) < min_train or positives < min_class or len(train) - positives < min_class:
            entry.update(status="insufficient_evidence", base=simulate(
                bars, fold, first, last, costs), gated=None)
            outcomes.append(entry)
            continue
        model = fit(train)
        gated = {}
        for index, action in fold.items():
            if action != BUY:
                gated[index] = action
                continue
            vector = features(bars, index)
            if vector is not None and score(model, vector) >= threshold:
                gated[index] = action
            else:
                entry["blocked"] += 1
        entry["base"] = simulate(bars, fold, first, last, costs)
        entry["gated"] = simulate(bars, gated, first, last, costs)
        outcomes.append(entry)
    usable = [row for row in outcomes if row["status"] == "ok"]
    complete = bool(usable) and len(usable) == len(outcomes)
    return {
        "family": family, "folds": len(outcomes), "usable_folds": len(usable),
        "status": "ok" if complete else "insufficient_evidence",
        "threshold": threshold, "min_train": min_train, "min_class": min_class,
        "samples": len(samples), "positives": sum(row["label"] for row in samples),
        "blocked": sum(row.get("blocked", 0) for row in outcomes),
        "base_ending_eur": round(sum(row["base"]["ending_eur"] for row in outcomes), 4)
        if complete else None,
        "gated_ending_eur": round(sum(row["gated"]["ending_eur"] for row in usable), 4)
        if complete else None,
        "outcomes": outcomes,
        "note": (f"Triple-Barrier {TARGET_BPS:.0f}/{STOP_BPS:.0f} bp, {MAX_BARS} Bars, "
                 "Training nur mit vor dem Fold aufgelösten Labels. Kein Orderrecht."),
    }


def pooled_gate(dataset, family, *, folds=3, costs_by_symbol=None,
                threshold=THRESHOLD, min_train=MIN_TRAIN, min_class=MIN_CLASS):
    """Train one gate across markets, then test each market chronologically.

    A single market often has too few resolved labels.  Pooling the same family
    across markets increases the training sample without mixing a market's
    future into its own test: every training label must resolve before the test
    window starts, and the fold boundaries are global timestamps.
    """
    if family not in SIGNALS:
        raise ValueError("Unbekannte Strategiefamilie.")
    if len(dataset) < 2:
        return {"status": "insufficient_evidence", "family": family,
                "reason": "Mindestens zwei Märkte für ein gepooltes Gate."}
    costs_by_symbol = costs_by_symbol or {}
    prepared, resolves = {}, []
    for symbol, (bars, _rules) in dataset.items():
        signals = SIGNALS[family](bars)
        costs = costs_by_symbol.get(symbol) or Costs(10, 5)
        rows = training_samples(bars, signals, costs=costs)
        prepared[symbol] = {"bars": bars, "signals": signals, "rows": rows}
        resolves.extend(row["resolve"] for row in rows if row.get("resolve") is not None)
    resolves.sort()
    if len(resolves) < min_train * folds:
        return {"status": "insufficient_evidence", "family": family,
                "samples": len(resolves),
                "reason": "Zu wenige aufgelöste Labels für ein gepooltes Gate."}
    edges = sorted({resolves[min(len(resolves) - 1, int(len(resolves) * step / folds))]
                    for step in range(folds + 1)})
    outcomes = []
    for fold in range(1, len(edges)):
        start = edges[fold]
        end = edges[fold + 1] if fold + 1 < len(edges) else None
        train = [row for pack in prepared.values() for row in pack["rows"]
                 if row.get("resolve") is not None and row["resolve"] < start]
        positives = sum(row["label"] for row in train)
        entry = {"fold": fold, "from": start, "to": end,
                 "train_samples": len(train), "train_positives": positives}
        if (len(train) < min_train or positives < min_class
                or len(train) - positives < min_class):
            entry["status"] = "insufficient_evidence"
            outcomes.append(entry)
            continue
        model = fit(train)
        base_total = gated_total = 0.0
        symbols = blocked = 0
        for symbol, pack in prepared.items():
            bars, signals = pack["bars"], pack["signals"]
            indices = sorted(index for index, _action in signals.items()
                             if 0 <= index < len(bars)
                             and bars[index].start >= start
                             and (end is None or bars[index].start < end))
            if not indices:
                continue
            first, last = min(indices), max(indices)
            if last - first < 20:
                continue
            fold_signals = {index: signals[index] for index in indices}
            gated = {}
            count = 0
            for index, action in fold_signals.items():
                if action != BUY:
                    gated[index] = action
                    continue
                vector = features(bars, index)
                if vector is not None and score(model, vector) >= threshold:
                    gated[index] = action
                else:
                    blocked += 1
                    count += 1
            costs = costs_by_symbol.get(symbol) or Costs(10, 5)
            try:
                base = simulate(bars, fold_signals, first, last, costs)
                gate = simulate(bars, gated, first, last, costs)
            except (ValueError, KeyError, TypeError):
                continue
            base_total += base["ending_eur"]
            gated_total += gate["ending_eur"]
            symbols += 1
        entry.update(status="ok", base_ending_eur=round(base_total, 4),
                     gated_ending_eur=round(gated_total, 4),
                     symbols=symbols, blocked=blocked)
        outcomes.append(entry)
    usable = [row for row in outcomes if row["status"] == "ok"]
    complete = bool(usable) and len(usable) == len(outcomes)
    return {"family": family, "status": "ok" if complete else "insufficient_evidence",
            "folds": len(outcomes), "usable_folds": len(usable),
            "threshold": threshold, "samples": len(resolves),
            "base_ending_eur": round(sum(row["base_ending_eur"] for row in usable), 4)
            if usable else None,
            "gated_ending_eur": round(sum(row["gated_ending_eur"] for row in usable), 4)
            if usable else None,
            "improved": bool(usable and sum(row["gated_ending_eur"]
                                            for row in usable)
                             > sum(row["base_ending_eur"] for row in usable)),
            "outcomes": outcomes,
            "note": ("Gepooltes Training über Märkte derselben Familie; jede Zeile "
                     "löst vor ihrem Testfenster auf. Kein Orderrecht.")}


def sweep_thresholds(bars, family, *, thresholds=(0.45, 0.50, 0.55, 0.60, 0.65),
                     folds=3, costs=None):
    """Show what a stricter gate blocks and what it changes."""
    rows = []
    for threshold in thresholds:
        result = walk_forward_gate(bars, family, folds=folds, costs=costs,
                                   threshold=threshold)
        rows.append({"threshold": threshold, "status": result["status"],
                     "base_ending_eur": result["base_ending_eur"],
                     "gated_ending_eur": result["gated_ending_eur"],
                     "blocked": result.get("blocked"),
                     "improved": bool(result["gated_ending_eur"] is not None
                                      and result["gated_ending_eur"]
                                      > result["base_ending_eur"])})
    return {"family": family, "folds": folds, "thresholds": rows,
            "note": "Eine höhere Schwelle blockiert mehr Einstiege; sie erzeugt keine."}


def main():
    parser = argparse.ArgumentParser(description="Meta-Labeling-Kosten-Gate auf den Weltmärkten")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    from execution_reality import execution_costs
    from global_markets import BY_SYMBOL, WorldMarkets
    from tools.global_backtest import prepared_dataset

    from cost_calibration import apply_to_execution

    apply_to_execution(args.data_dir)
    report_path = args.report or args.data_dir / "backtests" / "world-latest.json"
    source = json.loads(report_path.read_text(encoding="utf-8"))
    selected = {row["symbol"]: row["best"]["family"] for row in source.get("markets", ())}
    data = prepared_dataset(WorldMarkets(args.data_dir), min_bars=900, execution=True)
    if args.limit:
        data = dict(list(data.items())[:args.limit])
    rows, failures = [], {}
    for symbol, (bars, _rules) in sorted(data.items()):
        family = selected.get(symbol)
        if family is None:
            continue
        info = BY_SYMBOL.get(symbol)
        costs = execution_costs(info, bars) if info else Costs(10, 5)
        try:
            result = walk_forward_gate(bars, family, costs=costs)
        except (ValueError, KeyError, AttributeError, TypeError) as exc:
            failures[symbol] = str(exc)[:160]
            continue
        result["symbol"] = symbol
        result["name"] = info.name if info else symbol
        rows.append(result)
    improved = [row for row in rows if row["gated_ending_eur"] is not None
                and row["gated_ending_eur"] > row["base_ending_eur"]]
    payload = {
        "mode": "PAPER_ONLY", "source": "world-latest.json + EUR-Daten",
        "families": len(rows), "improved": len(improved), "failures": failures,
        "base_ending_eur": round(sum(row["base_ending_eur"] for row in rows
                                     if row["base_ending_eur"] is not None), 4),
        "gated_ending_eur": round(sum(row["gated_ending_eur"] for row in rows
                                     if row["gated_ending_eur"] is not None), 4),
        "insufficient": [row["symbol"] for row in rows
                         if row["status"] == "insufficient_evidence"],
        "rows": rows,
        "note": ("Das Gate filtert nur Primärsignale; es erzeugt keine eigenen Orders. "
                 "Ein besseres Papierergebnis ist kein Echtgeldnachweis."),
    }
    out = args.out or args.data_dir / "backtests" / "meta-label-gate.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    print(f"{len(rows)} Familien · {len(improved)} verbessert · "
          f"{len(payload['insufficient'])} ohne genug Labels")
    print(f"Basis {payload['base_ending_eur']:.2f} € · Gate {payload['gated_ending_eur']:.2f} €")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
