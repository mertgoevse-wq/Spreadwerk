"""Chronological offline training. These artifacts never enable live trading."""
import argparse
from collections import Counter
from dataclasses import asdict, replace
from datetime import UTC, datetime
import hashlib
import json
from math import isfinite
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from uuid import uuid4

from archive_training import training_market, training_plan
from model_data import BINANCE, csv_bars, fingerprint, multi_market_dataset, public_dataset
from model_data import summarize_live_quotes
from model_features import BUY, FEATURES, FeatureGuard, HOLD, LABELS, SELL, causal_examples
from model_portfolio import Risk, replay
from research_staging import ArchiveStaging


PROFILE = {
    "crypto_daily": {"seconds": 86400, "horizon": 4, "description": "Krypto · Tageskerzen"},
    "crypto_scalp": {"seconds": 1, "horizon": 12, "description": "Krypto · Sekunden"},
    "equity_swing": {"seconds": None, "horizon": 4, "description": "Aktien/ETF · Sitzungsbalken"},
}
SCOPES = ("core", "all_markets", "orderbook", "full_history")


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


DEFAULT_HYSTERESIS = (0.55, 0.55, 3, True)


def fit_lightgbm(rows, labels, *, rounds=65):
    import lightgbm as lgb
    import numpy as np

    counts = Counter(int(label) for label in labels)
    n_samples = len(labels)
    n_classes = max(len(counts), 1)
    weights = np.asarray(
        [n_samples / (n_classes * counts[int(label)]) for label in labels],
        dtype=np.float64,
    ) if n_samples else None
    dataset = lgb.Dataset(np.asarray(rows), label=labels, weight=weights, feature_name=list(FEATURES))
    params = {
        "objective": "multiclass", "num_class": 3, "num_leaves": 8, "max_depth": 3,
        "min_data_in_leaf": 20, "learning_rate": 0.06, "lambda_l2": 2.0,
        "feature_fraction": 0.8, "bagging_fraction": 0.8, "bagging_freq": 1,
        "num_threads": 2, "verbosity": -1, "deterministic": True, "force_col_wise": True, "seed": 41,
    }
    return lgb.train(params, dataset, num_boost_round=rounds)


def model_predict(model, rows):
    import numpy as np

    return model.predict(np.asarray(rows), num_threads=1)


def _trend_is_up(features):
    """Causal uptrend check using EMA20/EMA60, close vs EMA50, and 60-bar drawdown."""
    if len(features) <= 12:
        return True
    trend_20_60 = features[12]
    if not isfinite(trend_20_60):
        return True
    if len(features) > 13 and isfinite(features[13]) and features[13] <= 0.0:
        return False
    if len(features) > 19 and isfinite(features[19]) and features[19] < -0.15:
        return False
    return trend_20_60 > 0.0


def apply_hysteresis(rows_slice, outputs, params=DEFAULT_HYSTERESIS, *, guard=None):
    """Convert probability vectors into causal actions using hysteresis and optional DI guard."""
    buy_thresh, sell_thresh, min_hold_bars, trend_gate = params
    signals = {}
    di_blocked = 0
    holding_since = None
    for step_idx, (row, output) in enumerate(zip(rows_slice, outputs)):
        p_sell, _p_hold, p_buy = float(output[0]), float(output[1]), float(output[2])
        features = row[1]
        trend_ok = (not trend_gate) or _trend_is_up(features)
        if p_buy >= buy_thresh and p_buy > p_sell and trend_ok:
            action = BUY
            if guard is not None and guard.is_outlier(features):
                action = HOLD
                di_blocked += 1
            if action == BUY and holding_since is None:
                holding_since = step_idx
        elif ((p_sell >= sell_thresh and p_sell > p_buy)
              or (trend_gate and holding_since is not None and not trend_ok and p_sell > p_buy)):
            if holding_since is None or (step_idx - holding_since) >= min_hold_bars:
                action = SELL
                holding_since = None
            else:
                action = HOLD
        else:
            action = HOLD
        signals[row[0] + 1] = action
    return signals, di_blocked


def select_hysteresis(bars, rules, risk, rows_val, outputs_val, *, guard=None):
    """Select causal hysteresis parameters strictly on inner validation predictions."""
    if len(rows_val) < 15 or outputs_val is None or len(outputs_val) != len(rows_val):
        return DEFAULT_HYSTERESIS
    try:
        for output in outputs_val:
            if len(output) < 3 or not all(isfinite(float(value)) for value in output[:3]):
                return DEFAULT_HYSTERESIS
    except (TypeError, ValueError):
        return DEFAULT_HYSTERESIS
    first = rows_val[0][0] + 1
    last = rows_val[-1][0] + 1
    stress = replace(risk, fee_bps=max(20, 2 * risk.fee_bps), slippage_bps=max(20, 2 * risk.slippage_bps))
    passive = replay(bars, {first: BUY}, first, last, rules, risk, passive=True)
    trend = replay(bars, fixed_trend(bars, first, last), first, last, rules, risk)
    best_score = None
    best_params = DEFAULT_HYSTERESIS
    replay_cache = {}
    any_active = False
    for buy_thresh in (0.48, 0.52, 0.55, 0.60, 0.65):
        for sell_thresh in (0.45, 0.50, 0.55, 0.60):
            for min_hold_bars in (3, 5, 8, 12):
                for trend_gate in (True, False):
                    if not trend_gate and buy_thresh < 0.55:
                        continue
                    params = (buy_thresh, sell_thresh, min_hold_bars, trend_gate)
                    signals, _ = apply_hysteresis(rows_val, outputs_val, params, guard=guard)
                    cache_key = tuple(signals[row[0] + 1] for row in rows_val)
                    if cache_key not in replay_cache:
                        replay_cache[cache_key] = (
                            replay(bars, signals, first, last, rules, risk),
                            replay(bars, signals, first, last, rules, stress),
                        )
                    trade, stress_trade = replay_cache[cache_key]
                    if trade["fills"] > 0:
                        any_active = True
                    ending = trade["ending_eur"]
                    over_cash = ending - 25.0
                    over_trend = ending - trend["ending_eur"]
                    over_passive = ending - passive["ending_eur"]
                    stress_over_cash = stress_trade["ending_eur"] - 25.0
                    excess = (
                        0.40 * over_cash
                        + 0.35 * over_trend
                        + 0.25 * max(over_passive, -5.0)
                        + 0.25 * stress_over_cash
                    )
                    worst_dd = max(trade["max_drawdown_pct"], stress_trade["max_drawdown_pct"])
                    penalty = 0.0
                    if trade["drawdown_locked"]:
                        penalty += 50.0
                    if stress_trade["drawdown_locked"]:
                        penalty += 25.0
                    if trade["round_trips"] == 0:
                        penalty += 4.0 if trade["fills"] == 0 else 1.5
                    if not trend_gate:
                        penalty += 2.5
                    penalty += 0.35 * worst_dd + 1.5 * max(0.0, worst_dd - 7.5)
                    score = (
                        round(excess - penalty, 8),
                        not trade["drawdown_locked"],
                        not stress_trade["drawdown_locked"],
                        trade["round_trips"] > 0,
                        round(-worst_dd, 8),
                        trend_gate,
                        buy_thresh,
                        min_hold_bars,
                        sell_thresh,
                    )
                    if best_score is None or score > best_score:
                        best_score = score
                        best_params = params
    return best_params if any_active else DEFAULT_HYSTERESIS


def fixed_trend(bars, first, last):
    """A declared 20/80 close rule provides a non-ML baseline."""
    return {
        i: BUY if sum(bar.close for bar in bars[i - 20:i]) / 20 >
        sum(bar.close for bar in bars[i - 80:i]) / 80 else SELL
        for i in range(max(first, 80), last + 1)
    }


def evaluate(bars, rules, profile, directory, *, name, sentiment=(), staging=None, risk=None):
    risk = risk or Risk()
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
            hysteresis = DEFAULT_HYSTERESIS
            if len(train) >= 60:
                inner_cut = len(train) * 3 // 4
                inner_val = train[inner_cut:]
                inner_val_first = inner_val[0][0]
                inner_train = [row for row in train[:inner_cut] if row[3] < inner_val_first]
                if len(inner_train) >= 25 and len(inner_val) >= 15 and len({row[2] for row in inner_train}) >= 2:
                    try:
                        inner_features = [row[1] for row in inner_train]
                        inner_labels = [row[2] for row in inner_train]
                        inner_guard = FeatureGuard().fit(inner_features)
                        inner_model = fit_lightgbm(inner_features, inner_labels)
                        inner_outputs = model_predict(inner_model, [row[1] for row in inner_val])
                        hysteresis = select_hysteresis(
                            bars, rules, risk, inner_val, inner_outputs, guard=inner_guard,
                        )
                    except Exception:
                        hysteresis = DEFAULT_HYSTERESIS
            labels = [row[2] for row in train]
            train_features = [row[1] for row in train]
            guard = FeatureGuard().fit(train_features)
            model = fit_lightgbm(train_features, labels)
            outputs = model_predict(model, [row[1] for row in test])
            signals, di_blocked = apply_hysteresis(test, outputs, hysteresis, guard=guard)
            first, last = test_first + 1, test[-1][0] + 1
            trend = fixed_trend(bars, first, last)
            results = []
            stress = replace(risk, fee_bps=max(20, 2 * risk.fee_bps), slippage_bps=max(20, 2 * risk.slippage_bps))
            for case, cost in (("base", risk), ("stress", stress)):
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
                "di_blocked_signals": di_blocked,
                "hysteresis": {
                    "buy_thresh": hysteresis[0],
                    "sell_thresh": hysteresis[1],
                    "min_hold_bars": hysteresis[2],
                    "trend_gate": hysteresis[3],
                },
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
        "data_from": iso(bars[0].start) if bars else None,
        "data_until": iso(bars[-1].end) if bars else None,
        "di_blocked_signals": sum(window["di_blocked_signals"] for window in outcomes),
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


def _coerce_instant(value):
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        dt_utc = dt.astimezone(UTC)
        return dt_utc.isoformat(), dt_utc.timestamp()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        ts = float(value)
        return iso(ts), ts
    if isinstance(value, str):
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return value, dt.astimezone(UTC).timestamp()
    raise ValueError("Zeitstempel als ISO-8601-String, datetime oder Unix-Sekunden erforderlich.")


def _realtime_window(live_quotes, realtime_context):
    timestamps = []
    for quote in live_quotes or ():
        if not isinstance(quote, dict):
            continue
        for key in ("ts", "source_ts", "received_at"):
            raw = quote.get(key)
            if isinstance(raw, (int, float)) and not isinstance(raw, bool) and isfinite(raw) and raw > 0:
                timestamps.append(float(raw))
                break
    if live_quotes:
        quotes_count = len(live_quotes)
    elif isinstance(realtime_context, dict):
        quotes_count = sum(
            int(item.get("quote_count") or 0)
            for item in realtime_context.values()
            if isinstance(item, dict)
        )
    else:
        quotes_count = 0
    return {
        "from": iso(min(timestamps)) if timestamps else None,
        "until": iso(max(timestamps)) if timestamps else None,
        "quotes_count": int(quotes_count),
        "symbols": sorted(realtime_context.keys()) if isinstance(realtime_context, dict) else [],
    }


def append_training_ledger(directory, report, started_at, finished_at):
    """Append a compact, verifiable audit record for a completed training run."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    started_iso, started_ts = _coerce_instant(started_at)
    finished_iso, finished_ts = _coerce_instant(finished_at)
    duration_s = round(max(0.0, finished_ts - started_ts), 3)

    markets_raw = report.get("markets") or ()
    compact_markets = [
        {
            "symbol": market.get("symbol"),
            "rows": int(market.get("rows") or 0),
            "data_from": market.get("data_from"),
            "data_until": market.get("data_until"),
            "bars_sha256": market.get("bars_sha256"),
            "qualified": bool(market.get("qualified")),
            "di_blocked_signals": int(market.get("di_blocked_signals") or 0),
        }
        for market in markets_raw
        if isinstance(market, dict)
    ]

    data_from = report.get("data_from") or min(
        (m["data_from"] for m in compact_markets if m.get("data_from")), default=None,
    )
    data_until = report.get("data_until") or max(
        (m["data_until"] for m in compact_markets if m.get("data_until")), default=None,
    )

    rt_window = report.get("realtime_window") if isinstance(report.get("realtime_window"), dict) else {}
    rt_context = report.get("realtime_context") if isinstance(report.get("realtime_context"), dict) else {}
    realtime_quotes_count = rt_window.get("quotes_count")
    if realtime_quotes_count is None:
        realtime_quotes_count = sum(
            int(item.get("quote_count") or 0)
            for item in rt_context.values()
            if isinstance(item, dict)
        )

    di_blocked_total = (
        sum(m["di_blocked_signals"] for m in compact_markets)
        if compact_markets
        else int(report.get("di_blocked_signals") or 0)
    )
    cleanup_raw = report.get("cleanup") if isinstance(report.get("cleanup"), dict) else {}
    cleanup_summary = {
        "created": int(cleanup_raw.get("created") or 0),
        "deleted": int(cleanup_raw.get("deleted") or 0),
        "recovered": int(cleanup_raw.get("recovered") or 0),
        "remaining": int(cleanup_raw.get("remaining") or 0),
        "folder_removed": bool(cleanup_raw.get("folder_removed", False)),
        "artifact_gc_deleted": int(cleanup_raw.get("artifact_gc_deleted") or 0),
        "verified": bool(cleanup_raw.get("verified", False)),
    }

    entry = {
        "run_id": f"run-{uuid4().hex[:12]}",
        "started_at": started_iso,
        "finished_at": finished_iso,
        "duration_s": duration_s,
        "scope": report.get("scope"),
        "data_from": data_from,
        "data_until": data_until,
        "realtime_from": rt_window.get("from"),
        "realtime_until": rt_window.get("until"),
        "realtime_quotes_count": int(realtime_quotes_count),
        "venues_covered": list(report.get("venues_covered") or ()),
        "markets_count": len(compact_markets),
        "markets": compact_markets,
        "models_trained": list(report.get("models_trained") or ()),
        "qualified": bool(report.get("qualified")),
        "di_blocked_signals": di_blocked_total,
        "cleanup": cleanup_summary,
    }
    line = json.dumps(entry, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    with (directory / "training_ledger.jsonl").open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(line + "\n")
    return entry


def run(directory, *, profile_id="crypto_daily", csv_path=None, rules=None, news=(),
        scope="core", train_all=False, data_dir=None, live_quotes=(), progress=None, archive_symbols=None,
        basket_budget=250.0, max_markets=None):
    started_at = iso(datetime.now(UTC).timestamp())
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    base_dir = Path(data_dir) if data_dir is not None else directory.parent
    base_dir.mkdir(parents=True, exist_ok=True)
    profile = PROFILE[profile_id]
    if csv_path is None and scope not in SCOPES:
        raise ValueError(f"Unbekannter Modellumfang: {scope}")

    def emit(phase, percent, completed, total, current_market=None, **details):
        if progress is not None:
            progress({
                "type": "progress",
                "phase": phase,
                "percent": round(float(percent), 1),
                "completed": int(completed),
                "total": int(total),
                "current_market": current_market,
                **details,
            })

    deep_models = None
    orderbook_status = None
    archives = csv_path is None and scope == "full_history"
    orderbook_step = int(csv_path is None and (scope == "orderbook" or (archives and train_all)))
    archive_coverage = {}
    archive_markets = []
    basket_markets = {}
    basket_end = int(datetime.fromisoformat(started_at).replace(
        hour=0, minute=0, second=0, microsecond=0).timestamp())
    risk = Risk(fee_bps=80, slippage_bps=5) if archives else Risk()
    historical_venues = set()
    with ArchiveStaging(base_dir).run() as staging:
        if csv_path is None:
            if profile_id != "crypto_daily":
                raise ValueError("Für dieses Profil eine eigene chronologische CSV angeben.")
            emit("discovering", 5, 0, 1, None)
            market_scope = "core" if scope == "orderbook" else scope
            if archives:
                plans, archive_coverage = training_plan(archive_symbols)
                if max_markets:
                    plans = plans[:max(1, int(max_markets))]
                realtime_context = summarize_live_quotes(live_quotes)
                venues_covered = sorted({venue for info in realtime_context.values() for venue in info.get("venues", ())})
                market_count = len(plans)
                planned = Counter(plan.venue for plan in plans)
                emit("discovering", 9, 0, market_count,
                     detail=" · ".join(f"{venue} {count}" for venue, count in sorted(planned.items())))
            else:
                dataset, realtime_context, venues_covered = multi_market_dataset(
                    scope=market_scope, staging=staging, live_quotes=live_quotes,
                    max_markets=max_markets,
                )
                market_count = len(dataset)
        else:
            if rules is None:
                raise ValueError("Mindestmenge, Mindestwert und Mengenschritt des Handelsplatzes angeben.")
            dataset = {csv_path.stem: (csv_bars(csv_path), rules)}
            realtime_context = {}
            venues_covered = []
            market_count = len(dataset)

        total_steps = market_count + (2 if train_all else 0) + orderbook_step
        evaluated = []
        primary = None
        def load_markets():
            if not archives:
                for name, (bars, limits) in dataset.items():
                    yield name, name, bars, limits, None
                return
            for index, plan in enumerate(plans):
                emit("archive", 10 + 70 * index / max(total_steps, 1), index, total_steps, plan.key,
                     from_date=str(plan.start), to_date=str(plan.end))
                bars, limits, source = training_market(plan)
                yield plan.key, plan.symbol, bars, limits, source

        if csv_path is None:
            from news_feed import market_sentiment, read_news_scores
            live_news = read_news_scores(directory / "finbert-news-scores.json")
        for index, (name, symbol, bars, limits, source) in enumerate(load_markets()):
            if source is not None:
                source["trained"] = bool(bars)
                archive_markets.append(source)
                if source["venue"] == "Bitvavo":
                    basket_markets[name] = (
                        [bar for bar in bars if bar.start >= basket_end - 260 * 86_400], limits)
            if not bars:
                continue
            if train_all and (primary is None or (symbol == "BTCEUR" and primary[0] != "BTCEUR")):
                primary = symbol, bars, limits
            emit("lightgbm", 10 + 70 * index / max(total_steps, 1), index, total_steps, name,
                 from_date=iso(bars[0].start), to_date=iso(bars[-1].end))
            sentiment = news if csv_path is not None else (*news, *market_sentiment(live_news, symbol))
            result = evaluate(bars, limits, profile, directory, name=name, sentiment=sentiment,
                              staging=None if archives else staging, risk=risk)
            if source is not None:
                historical_venues.add(source["venue"])
                result["archive"] = source
            evaluated.append(result)
            emit("lightgbm", 10 + 70 * (index + 1) / max(total_steps, 1), index + 1, total_steps, name)

        if not evaluated:
            raise ValueError("Keine EUR-Märkte mit ausreichend zusammenhängenden Tageskerzen verfügbar.")
        if train_all:
            from model_experiments import run_experiments

            primary_symbol, primary_bars, primary_rules = primary
            step_base = market_count
            exp_report = run_experiments(
                primary_bars, primary_rules, directory,
                market=primary_symbol, algorithm="both", staging=staging, risk=risk,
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

    basket = None
    if basket_markets:
        from walk_forward import evaluate_basket

        emit("basket", 83, total_steps - orderbook_step, total_steps)
        basket = evaluate_basket(basket_markets, budget=basket_budget,
                                 cutoff=basket_end - 60 * 86_400, end=basket_end)
        basket["universe"] = "Bitvavo EUR · heute gelistet"

    staging_audit = staging.audit()
    if not staging_audit["verified"] or staging_audit["remaining"] != 0:
        raise RuntimeError(f"Die Löschung der temporären Forschungsdateien wurde nicht bestätigt: {staging_audit}")

    if orderbook_step:
        emit("orderbook", 88, total_steps - 1, total_steps, "BTCEUR")
        try:
            import orderbook_lab

            train_orderbook = orderbook_lab.run_latest if archives else orderbook_lab.run
            ob_report = train_orderbook(base_dir, output=directory)
            orderbook_status = {
                key: ob_report[key] for key in
                ("status", "qualified", "coverage", "source", "error", "reused")
                if key in ob_report
            }
        except Exception as exc:
            orderbook_status = {"status": "error", "error": str(exc)}

    models_trained = ["LightGBM"]
    if deep_models is not None:
        models_trained.append("PyTorch LSTM")
        ppo_engine = (deep_models.get("ppo") or {}).get("engine")
        if ppo_engine:
            models_trained.append(ppo_engine)
    if (orderbook_status is not None and orderbook_status.get("status") == "complete"
            and not orderbook_status.get("reused")):
        models_trained.append("LightGBM Orderbook 1m")

    data_from = min((item["data_from"] for item in evaluated if item.get("data_from")), default=None)
    data_until = max((item["data_until"] for item in evaluated if item.get("data_until")), default=None)
    realtime_window = _realtime_window(live_quotes, realtime_context)
    finished_at = iso(datetime.now(UTC).timestamp())

    report = {
        "status": "complete",
        "profile": profile_id,
        "profile_label": profile["description"],
        "ts": finished_at,
        "source": "public_eur_daily_archives" if archives else BINANCE if csv_path is None else "user_csv",
        "scope": scope if csv_path is None else "user_csv",
        "data_from": data_from,
        "data_until": data_until,
        "realtime_window": realtime_window,
        "venues_covered": sorted(historical_venues | set(venues_covered)) if archives else list(venues_covered),
        "models_trained": models_trained,
        "realtime_context": realtime_context,
        "deep_models": deep_models,
        "basket": basket,
        "features": list(FEATURES),
        "risk": asdict(risk),
        "initial_eur": 25,
        "markets": evaluated,
        "di_blocked_signals": sum(item.get("di_blocked_signals", 0) for item in evaluated),
        "qualified": any(item["qualified"] for item in evaluated),
        "assumptions": ("Zeitlich getestete Schlusskurssignale mit Ausführung zum nächsten Eröffnungskurs. "
                        "Historische Orderbuch- und Nachrichtenfelder bleiben bei Bedarf leer. "
                        "Der Endwert bewertet Restbestände nach modellierten Verkaufskosten."),
    }
    if orderbook_status is not None:
        report["orderbook"] = orderbook_status
    if archives:
        report["archive_training"] = {"coverage": archive_coverage, "planned": market_count,
                                      "trained": len(evaluated), "markets": archive_markets}

    emit("cleanup", 96, total_steps, max(1, total_steps), None)
    report_filename = f"{profile_id}.json"
    removed_count = _gc_artifacts(directory, report, report_filename)
    report["cleanup"] = {**staging_audit, "artifact_gc_deleted": removed_count}
    atomic_write(directory / report_filename, json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    append_training_ledger(directory, report, started_at, finished_at)
    emit("complete", 100, total_steps, max(1, total_steps), None)
    return report


def main():
    parser = argparse.ArgumentParser(description="Spreadwerk CPU-Modellprüfung")
    parser.add_argument("--output", type=Path, default=Path("data") / "models")
    parser.add_argument("--profile", choices=PROFILE, default="crypto_daily")
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--rules", type=Path, help="JSON mit step, min_base und min_quote als Dezimalstrings")
    parser.add_argument("--sentiment", type=Path, help="JSONL aus der FinBERT-Pipeline für genau diesen Markt")
    parser.add_argument("--scope", choices=SCOPES, default="core")
    parser.add_argument("--market", action="append", help="Öffentliches EUR-Paar im scope full_history eingrenzen, z. B. BTCEUR")
    parser.add_argument("--max-markets", type=int, default=0, help="Lauf auf die ersten N Märkte begrenzen (0 = alle).")
    parser.add_argument("--all-models", action="store_true")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--basket-budget", type=float, default=250.0)
    parser.add_argument("--live-quotes-stdin", action="store_true")
    args = parser.parse_args()
    if args.market and (args.scope != "full_history" or args.csv):
        parser.error("--market setzt --scope full_history voraus")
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
        basket_budget=args.basket_budget,
        archive_symbols=args.market,
        max_markets=args.max_markets or None,
        progress=lambda event: print(json.dumps(event, ensure_ascii=False), flush=True),
    )
    print(json.dumps({
        k: report[k]
        for k in ("status", "profile", "scope", "ts", "qualified", "venues_covered", "models_trained", "cleanup")
    }, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
