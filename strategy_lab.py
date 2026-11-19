"""Chronological offline training. These artifacts never enable live trading."""
import argparse
from collections import Counter
from dataclasses import asdict, replace
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from model_data import BINANCE, csv_bars, fingerprint, multi_market_dataset, public_dataset
from model_features import BUY, FEATURES, LABELS, SELL, causal_examples, prediction
from model_portfolio import Risk, replay
from research_staging import ArchiveStaging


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


def evaluate(bars, rules, profile, directory, *, name, sentiment=(), staging=None):
    risk = Risk()
    horizon = profile["horizon"]
    hurdle = 2 * (risk.fee_bps + risk.slippage_bps)
    seconds = profile["seconds"]
    if seconds and any(a.end != b.start or a.end - a.start != seconds for a, b in zip(bars, bars[1:])):
        raise ValueError("Unterbrochene Zeitreihe. Für das ausgewählte Profil sind zusammenhängende Balken nötig.")
    rows = list(causal_examples(bars, horizon, hurdle, sentiment))

    def _train_folds():
        outcomes = []
        model = None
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
        return outcomes, model

    if staging is not None:
        with staging.archive() as temp_path:
            serialized = json.dumps(
                [[row[0], [None if value != value else value for value in row[1]], row[2], row[3]]
                 for row in rows],
                allow_nan=False,
            )
            temp_path.write_text(serialized, encoding="utf-8")
            outcomes, model = _train_folds()
    else:
        outcomes, model = _train_folds()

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


def _extract_artifacts(payload, referenced):
    if not isinstance(payload, dict):
        return
    for market in payload.get("markets") or ():
        if isinstance(market, dict) and isinstance(market.get("artifact"), str):
            referenced.add(market["artifact"])
    deep = payload.get("deep_models")
    if isinstance(deep, dict):
        for key in ("lstm", "ppo"):
            part = deep.get(key)
            if isinstance(part, dict) and isinstance(part.get("artifact"), str):
                referenced.add(part["artifact"])
    for key in ("lstm", "ppo"):
        part = payload.get(key)
        if isinstance(part, dict) and isinstance(part.get("artifact"), str):
            referenced.add(part["artifact"])


def _gc_artifacts(directory, report, report_filename):
    referenced = set()
    _extract_artifacts(report, referenced)
    for filename in ("crypto_daily.json", "experimental-both.json", "crypto_orderbook_1m.json", report_filename):
        if filename == report_filename:
            continue
        candidate = directory / filename
        if candidate.is_file():
            try:
                _extract_artifacts(json.loads(candidate.read_text(encoding="utf-8")), referenced)
            except (OSError, ValueError):
                pass
    removed = 0
    for pattern in ("*.lightgbm.txt", "*.lstm.pt", "*.ppo.zip"):
        for artifact in directory.glob(pattern):
            if artifact.name not in referenced:
                artifact.unlink(missing_ok=True)
                removed += 1
    return removed


def run(directory, *, profile_id="crypto_daily", csv_path=None, rules=None, news=(),
        scope="core", train_all=False, data_dir=None, live_quotes=(), progress=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    base_dir = Path(data_dir) if data_dir is not None else directory.parent
    base_dir.mkdir(parents=True, exist_ok=True)
    profile = PROFILE[profile_id]
    if csv_path is None and scope not in ("core", "all_markets", "orderbook"):
        raise ValueError(f"Unbekannter Modellumfang: {scope}")

    def emit(phase, percent, completed, total, current_market=None):
        if progress is not None:
            progress({
                "type": "progress",
                "phase": phase,
                "percent": round(float(percent), 1),
                "completed": int(completed),
                "total": int(total),
                "current_market": current_market,
            })

    deep_models = None
    orderbook_status = None
    with ArchiveStaging(base_dir).run() as staging:
        if csv_path is None:
            if profile_id != "crypto_daily":
                raise ValueError("Für dieses Profil eine eigene chronologische CSV angeben.")
            emit("discovering", 5, 0, 1, None)
            market_scope = "core" if scope == "orderbook" else scope
            dataset, realtime_context, venues_covered = multi_market_dataset(
                scope=market_scope, staging=staging, live_quotes=live_quotes,
            )
            if not dataset:
                raise ValueError("Keine EUR-Märkte mit mindestens 220 zusammenhängenden Tageskerzen verfügbar.")
        else:
            if rules is None:
                raise ValueError("Mindestmenge, Mindestwert und Mengenschritt des Handelsplatzes angeben.")
            dataset = {csv_path.stem: (csv_bars(csv_path), rules)}
            realtime_context = {}
            venues_covered = []

        orderbook_step = 1 if (scope == "orderbook" and csv_path is None) else 0
        total_steps = len(dataset) + (2 if train_all else 0) + orderbook_step
        evaluated = []
        for index, (name, (bars, limits)) in enumerate(dataset.items()):
            emit("lightgbm", 10 + 70 * index / max(total_steps, 1), index, total_steps, name)
            evaluated.append(evaluate(bars, limits, profile, directory, name=name, sentiment=news, staging=staging))
            emit("lightgbm", 10 + 70 * (index + 1) / max(total_steps, 1), index + 1, total_steps, name)

        if train_all:
            from model_experiments import run_experiments

            primary_symbol = "BTCEUR" if "BTCEUR" in dataset else next(iter(dataset))
            primary_bars, primary_rules = dataset[primary_symbol]
            step_base = len(dataset)
            exp_report = run_experiments(
                primary_bars, primary_rules, directory,
                market=primary_symbol, algorithm="both", staging=staging,
                progress=lambda phase: emit(
                    phase,
                    10 + 70 * (step_base + (1 if phase == "ppo" else 0)) / max(total_steps, 1),
                    step_base + (1 if phase == "ppo" else 0),
                    total_steps,
                    primary_symbol,
                ),
            )
            deep_models = {
                "market": primary_symbol,
                "train": exp_report["train"],
                "test": exp_report["test"],
                "test_from": exp_report["test_from"],
                "test_until": exp_report["test_until"],
                "lstm": exp_report["lstm"],
                "ppo": exp_report["ppo"],
                "baseline": exp_report["baseline"],
            }

    staging_audit = staging.audit()
    if not staging_audit["verified"] or staging_audit["remaining"] != 0:
        raise RuntimeError(f"Die Löschung der temporären Forschungsdateien wurde nicht bestätigt: {staging_audit}")

    if scope == "orderbook" and csv_path is None:
        emit("orderbook", 88, max(0, total_steps - 1), max(1, total_steps), "BTCEUR")
        try:
            import orderbook_lab

            ob_report = orderbook_lab.run(base_dir)
            orderbook_status = {
                "status": ob_report.get("status", "complete"),
                "qualified": ob_report.get("qualified"),
                "coverage": ob_report.get("coverage"),
            }
        except Exception as exc:
            orderbook_status = {"status": "error", "error": str(exc)}

    models_trained = ["LightGBM"]
    if deep_models is not None:
        models_trained.append("PyTorch LSTM")
        ppo_engine = (deep_models.get("ppo") or {}).get("engine")
        if ppo_engine:
            models_trained.append(ppo_engine)
    if orderbook_status is not None and orderbook_status.get("status") == "complete":
        models_trained.append("LightGBM Orderbook 1m")

    report = {
        "status": "complete",
        "profile": profile_id,
        "profile_label": profile["description"],
        "ts": iso(datetime.now(UTC).timestamp()),
        "source": BINANCE if csv_path is None else "user_csv",
        "scope": scope if csv_path is None else "user_csv",
        "venues_covered": list(venues_covered),
        "models_trained": models_trained,
        "realtime_context": realtime_context,
        "deep_models": deep_models,
        "features": list(FEATURES),
        "risk": asdict(Risk()),
        "initial_eur": 25,
        "markets": evaluated,
        "qualified": any(item["qualified"] for item in evaluated),
        "assumptions": ("Zeitlich getestete Schlusskurssignale mit Ausführung zum nächsten Eröffnungskurs. "
                        "Historische Orderbuch- und Nachrichtenfelder bleiben bei Bedarf leer. "
                        "Der Endwert bewertet Restbestände nach modellierten Verkaufskosten."),
    }
    if orderbook_status is not None:
        report["orderbook"] = orderbook_status

    emit("cleanup", 96, total_steps, max(1, total_steps), None)
    report_filename = f"{profile_id}.json"
    removed_count = _gc_artifacts(directory, report, report_filename)
    report["cleanup"] = {**staging_audit, "artifact_gc_deleted": removed_count}
    atomic_write(directory / report_filename, json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    emit("complete", 100, total_steps, max(1, total_steps), None)
    return report


def main():
    parser = argparse.ArgumentParser(description="Spreadwerk CPU-Modellprüfung")
    parser.add_argument("--output", type=Path, default=Path("data") / "models")
    parser.add_argument("--profile", choices=PROFILE, default="crypto_daily")
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--rules", type=Path, help="JSON mit step, min_base und min_quote als Dezimalstrings")
    parser.add_argument("--sentiment", type=Path, help="JSONL aus der FinBERT-Pipeline für genau diesen Markt")
    parser.add_argument("--scope", choices=("core", "all_markets", "orderbook"), default="core")
    parser.add_argument("--all-models", action="store_true")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--live-quotes-stdin", action="store_true")
    args = parser.parse_args()
    rules = json.loads(args.rules.read_text(encoding="utf-8")) if args.rules else None
    news = ()
    if args.sentiment:
        from sentiment_worker import read_scores
        if not args.csv:
            parser.error("--sentiment benötigt eine symbolbezogene --csv")
        news = read_scores(args.sentiment)
    live_quotes = ()
    if args.live_quotes_stdin:
        raw = sys.stdin.read().strip()
        if raw:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                live_quotes = tuple(parsed)
    report = run(
        args.output,
        profile_id=args.profile,
        csv_path=args.csv,
        rules=rules,
        news=news,
        scope=args.scope,
        train_all=args.all_models,
        data_dir=args.data_dir,
        live_quotes=live_quotes,
        progress=lambda event: print(json.dumps(event, ensure_ascii=False), flush=True),
    )
    print(json.dumps({
        k: report[k]
        for k in ("status", "profile", "scope", "ts", "qualified", "venues_covered", "models_trained", "cleanup")
    }, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
