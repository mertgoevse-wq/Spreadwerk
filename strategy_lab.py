"""Chronological offline training. These artifacts never enable live trading."""
import argparse
from collections import Counter
from dataclasses import asdict, replace
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from model_data import BINANCE, csv_bars, fingerprint, public_dataset
from model_features import BUY, FEATURES, LABELS, SELL, causal_examples, prediction
from model_portfolio import Risk, replay


PROFILE = {
    "crypto_daily": {"seconds": 86400, "horizon": 4, "description": "Krypto · Tageskerzen"},
    "crypto_scalp": {"seconds": 1, "horizon": 12, "description": "Krypto · Sekunden"},
    "equity_swing": {"seconds": None, "horizon": 4, "description": "Aktien/ETF · Sitzungsbalken"},
}


def iso(value):
    return datetime.fromtimestamp(value, UTC).isoformat()


def folds(size):
    start = max(100, size // 2)
    if size - start < 90:
        raise ValueError("Mindestens 190 beschriftete Beobachtungen für drei zeitliche Prüfabschnitte erforderlich.")
    cuts = [start + (size - start) * index // 3 for index in range(4)]
    return zip(cuts, cuts[1:])


def atomic_write(path, value):
    with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(value)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def fit_lightgbm(rows, labels, *, rounds=65):
    import lightgbm as lgb
    import numpy as np

    dataset = lgb.Dataset(np.asarray(rows), label=labels, feature_name=list(FEATURES))
    params = {
        "objective": "multiclass", "num_class": 3, "num_leaves": 8, "max_depth": 3,
        "min_data_in_leaf": 16, "learning_rate": 0.06, "num_threads": 2, "verbosity": -1,
        "deterministic": True, "force_col_wise": True, "seed": 41,
    }
    return lgb.train(params, dataset, num_boost_round=rounds)


def model_predict(model, rows):
    import numpy as np

    return model.predict(np.asarray(rows), num_threads=1)


def fixed_trend(bars, first, last):
    """A declared 20/80 close rule provides a non-ML baseline."""
    return {
        i: BUY if sum(bar.close for bar in bars[i - 20:i]) / 20 >
        sum(bar.close for bar in bars[i - 80:i]) / 80 else SELL
        for i in range(max(first, 80), last + 1)
    }


def evaluate(bars, rules, profile, directory, *, name, sentiment=()):
    risk = Risk()
    horizon = profile["horizon"]
    hurdle = 2 * (risk.fee_bps + risk.slippage_bps)
    seconds = profile["seconds"]
    if seconds and any(a.end != b.start or a.end - a.start != seconds for a, b in zip(bars, bars[1:])):
        raise ValueError("Unterbrochene Zeitreihe. Für das ausgewählte Profil sind zusammenhängende Balken nötig.")
    rows = list(causal_examples(bars, horizon, hurdle, sentiment))
    outcomes = []
    for left, right in folds(len(rows)):
        test_first = rows[left][0]
        train = [row for row in rows[:left] if row[3] < test_first]
        test = rows[left:right]
        labels = [row[2] for row in train]
        model = fit_lightgbm([row[1] for row in train], labels)
        outputs = model_predict(model, [row[1] for row in test])
        signals = {row[0] + 1: prediction(output)[0] for row, output in zip(test, outputs)}
        first, last = test_first + 1, test[-1][0] + 1
        trend = fixed_trend(bars, first, last)
        results = []
        for case, cost in (("base", risk), ("stress", replace(risk, fee_bps=20, slippage_bps=20))):
            trade = replay(bars, signals, first, last, rules, cost)
            passive = replay(bars, {first: BUY}, first, last, rules, cost, passive=True)
            fixed = replay(bars, trend, first, last, rules, cost)
            results.append({"case": case, "strategy": trade, "passive": passive,
                            "fixed_trend": fixed, "cash_eur": 25,
                            "over_passive_eur": round(trade["ending_eur"] - passive["ending_eur"], 8)})
        outcomes.append({
            "training_until": iso(bars[train[-1][3]].start),
            "test_from": iso(bars[first].start), "test_until": iso(bars[last].end),
            "train_rows": len(train), "test_rows": len(test),
            "accuracy_pct": round(100 * sum(signals[row[0] + 1] == row[2] for row in test) / len(test), 3),
            "labels": {LABELS[key]: value for key, value in Counter(labels).items()},
            "signals": {LABELS[key]: value for key, value in Counter(signals.values()).items()},
            "results": results,
        })
    content = model.model_to_string()
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    target = directory / f"{digest[:24]}.lightgbm.txt"
    atomic_write(target, content)
    profits = [case for window in outcomes for case in window["results"]]
    qualified = all(case["strategy"]["ending_eur"] > 25 and case["over_passive_eur"] > 0
                    and case["strategy"]["ending_eur"] > case["fixed_trend"]["ending_eur"]
                    and case["strategy"]["round_trips"] > 0 and not case["strategy"]["drawdown_locked"]
                    for case in profits)
    return {
        "symbol": name, "rows": len(bars), "bars_sha256": fingerprint(bars), "model_sha256": digest,
        "artifact": target.name, "folds": outcomes, "qualified": qualified,
        "input_coverage": {
            "orderbook_rows": sum(row[1][8] == row[1][8] for row in rows),
            "sentiment_rows": sum(row[1][10] == row[1][10] for row in rows),
        },
    }


def run(directory, *, profile_id="crypto_daily", csv_path=None, rules=None, news=()):
    profile = PROFILE[profile_id]
    if csv_path is None:
        if profile_id != "crypto_daily":
            raise ValueError("Für dieses Profil eine eigene chronologische CSV angeben.")
        dataset = public_dataset()
    else:
        if rules is None:
            raise ValueError("Mindestmenge, Mindestwert und Mengenschritt des Handelsplatzes angeben.")
        dataset = {csv_path.stem: (csv_bars(csv_path), rules)}
    directory.mkdir(parents=True, exist_ok=True)
    evaluated = [evaluate(bars, limits, profile, directory, name=name, sentiment=news)
                 for name, (bars, limits) in dataset.items()]
    report = {
        "status": "complete", "profile": profile_id, "profile_label": profile["description"],
        "ts": iso(datetime.now(UTC).timestamp()), "source": BINANCE if csv_path is None else "user_csv",
        "features": list(FEATURES), "risk": asdict(Risk()), "initial_eur": 25,
        "markets": evaluated, "qualified": any(item["qualified"] for item in evaluated),
        "assumptions": ("Zeitlich getestete Schlusskurssignale mit Ausführung zum nächsten Eröffnungskurs. "
                        "Historische Orderbuch- und Nachrichtenfelder bleiben bei Bedarf leer. "
                        "Der Endwert bewertet Restbestände nach modellierten Verkaufskosten."),
    }
    atomic_write(directory / f"{profile_id}.json", json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return report


def main():
    parser = argparse.ArgumentParser(description="Spreadwerk CPU-Modellprüfung")
    parser.add_argument("--output", type=Path, default=Path("data") / "models")
    parser.add_argument("--profile", choices=PROFILE, default="crypto_daily")
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--rules", type=Path, help="JSON mit step, min_base und min_quote als Dezimalstrings")
    parser.add_argument("--sentiment", type=Path, help="JSONL aus der FinBERT-Pipeline für genau diesen Markt")
    args = parser.parse_args()
    rules = json.loads(args.rules.read_text(encoding="utf-8")) if args.rules else None
    news = ()
    if args.sentiment:
        from sentiment_worker import read_scores
        if not args.csv:
            parser.error("--sentiment benötigt eine symbolbezogene --csv")
        news = read_scores(args.sentiment)
    report = run(args.output, profile_id=args.profile, csv_path=args.csv, rules=rules, news=news)
    print(json.dumps({k: report[k] for k in ("status", "profile", "ts", "qualified")}), flush=True)


if __name__ == "__main__":
    main()
