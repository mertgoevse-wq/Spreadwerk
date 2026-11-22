"""Pre-registered paper forward test for the three reduced carry candidates.

The test is deliberately separate from the backtest.  The candidates, the
fixed fee assumption, the horizon and the abort rules are written *before* the
first forward entry.  A later status may only report what the fresh daily data
after ``start_date`` proves; it never backfills an entry and never promotes a
policy.

The three candidates come from the reduced maker-fee scenario (2 bp spot /
2 bp perp) only.  That scenario is an assumption, not a measured fill.  The
same report therefore carries a realistic Binance Regular overlay (7.5 bp spot
with BNB, 1.8 bp perp maker) and aborts a candidate whose realistic net turns
negative.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from statistics import fmean, pstdev

from funding_carry import (
    _bars_from_cache, _daily_funding, _date, _funding_from_cache, _metrics,
    load_market,
)

CANDIDATES = ("BTCUSDT", "ETHUSDT", "XRPUSDT")
REGISTRATION_NAME = "carry-registration.json"
REPORT_NAME = "carry-forward.json"

FIXED_MAKER_SPOT_BPS = 2.0
FIXED_MAKER_PERP_BPS = 2.0
FIXED_ADVERSE_BPS = 1.0
FIXED_SPOT_COST_BPS = FIXED_MAKER_SPOT_BPS + FIXED_ADVERSE_BPS
FIXED_PERP_COST_BPS = FIXED_MAKER_PERP_BPS + FIXED_ADVERSE_BPS
REALISTIC_SPOT_COST_BPS = 8.5
REALISTIC_PERP_COST_BPS = 2.8

HOLD_DAYS = 14
LOOKBACK_DAYS = 5
ENTRY_BPS = 0.5
MIN_CLOSED_TRADES = 6
HORIZON_DAYS = 90
MAX_DRAWDOWN_PCT = 1.5
MAX_CONSECUTIVE_LOSSES = 3
DRIFT_ALERT_PP = 0.10
STALE_DAYS = 3
MIN_FUNDING_COVERAGE = 0.90
CUSUM_LIMIT = 3.0


def _now(now=None):
    return now or datetime.now(UTC)


def registration_path(data_dir):
    return Path(data_dir) / "forward-test" / REGISTRATION_NAME


def report_path(data_dir):
    return Path(data_dir) / "backtests" / REPORT_NAME


def write_report(data_dir, payload):
    """Write the forward report atomically; callers never edit the registration."""
    path = report_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(path)
    return path


def load_registration(data_dir):
    try:
        payload = json.loads(registration_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _baselines(data_dir):
    """Read the reduced-scenario backtest baselines without inventing them."""
    try:
        payload = json.loads(
            (Path(data_dir) / "backtests" / "maker-fill.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return {}
    reduced = ((payload.get("scenarios") or {}).get("reduced") or {}).get("carry") or {}
    return {
        row["symbol"]: {
            "mean_net_pct": row.get("mean_net_pct"),
            "holdout_net_pct": row.get("holdout_net_pct"),
            "trades": row.get("trades"),
        }
        for row in reduced.get("results") or ()
        if isinstance(row, dict) and row.get("symbol") in CANDIDATES
    }


def register(data_dir, *, started_at=None, horizon_days=HORIZON_DAYS,
             min_closed=MIN_CLOSED_TRADES, candidates=CANDIDATES):
    """Write the pre-registration once; an existing file is returned unchanged."""
    path = registration_path(data_dir)
    existing = load_registration(data_dir)
    if existing is not None:
        return existing
    moment = started_at or _now()
    if isinstance(moment, date) and not isinstance(moment, datetime):
        moment = datetime(moment.year, moment.month, moment.day, tzinfo=UTC)
    baselines = _baselines(data_dir)
    rows = []
    for symbol in candidates:
        baseline = baselines.get(symbol) or {}
        rows.append({
            "symbol": symbol,
            "baseline_mean_pct": baseline.get("mean_net_pct"),
            "baseline_holdout_pct": baseline.get("holdout_net_pct"),
            "baseline_trades": baseline.get("trades"),
        })
    payload = {
        "version": 1,
        "started_at": moment.isoformat(timespec="seconds"),
        "start_date": moment.date().isoformat(),
        "horizon_days": int(horizon_days),
        "min_closed_trades": int(min_closed),
        "hold_days": HOLD_DAYS,
        "lookback_days": LOOKBACK_DAYS,
        "entry_bps_per_8h": ENTRY_BPS,
        "fixed_costs": {
            "spot_maker_bps": FIXED_MAKER_SPOT_BPS,
            "perp_maker_bps": FIXED_MAKER_PERP_BPS,
            "adverse_bps": FIXED_ADVERSE_BPS,
            "spot_total_bps": FIXED_SPOT_COST_BPS,
            "perp_total_bps": FIXED_PERP_COST_BPS,
            "scenario": "assumption_reduced",
            "measured_fill": False,
        },
        "realistic_costs": {
            "spot_total_bps": REALISTIC_SPOT_COST_BPS,
            "perp_total_bps": REALISTIC_PERP_COST_BPS,
            "scenario": "binance_regular_bnb_discount_plus_adverse",
        },
        "candidates": rows,
        "abort": {
            "max_drawdown_pct": MAX_DRAWDOWN_PCT,
            "max_consecutive_losses": MAX_CONSECUTIVE_LOSSES,
            "negative_drift_pp": -DRIFT_ALERT_PP,
            "max_stale_days": STALE_DAYS,
            "min_funding_coverage": MIN_FUNDING_COVERAGE,
            "realistic_mean_floor_pct": 0.0,
        },
        "promotion_allowed": False,
        "note": (
            "Vorab registriert. Die festen 2/2-bp-Maker-Gebühren sind eine "
            "Annahme, kein gemessener Fill. Der realistische Binance-Regular-"
            "Satz mit BNB-Rabatt (7,5/1,8 bp) wird separat ausgewiesen. Kein "
            "Status öffnet die 5-Gate-Schleuse oder erlaubt Echtgeld."
        ),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(path)
    return payload


def _frame(loaded):
    spot = {_date(bar.start): bar for bar in _bars_from_cache(loaded, "spot")}
    perp = {_date(bar.start): bar for bar in _bars_from_cache(loaded, "perp")}
    points = _funding_from_cache(loaded)
    days = sorted(set(spot) & set(perp))
    return {
        "spot": spot,
        "perp": perp,
        "days": days,
        "funding": _daily_funding(points),
        "funding_points": points,
    }


def _funding_pct(frame, entry_day, exit_day):
    spot_entry = frame["spot"][entry_day].open
    perp_entry = frame["perp"][entry_day].open
    entry_ts = frame["spot"][entry_day].start
    exit_ts = frame["spot"][exit_day].start
    events = [point for point in frame["funding_points"]
              if entry_ts < point["ts"] < exit_ts]
    paid = sum(point["rate"] * (point["mark"] or perp_entry) / spot_entry
               for point in events)
    return paid * 100, len(events)


def _basis_pct(frame, entry_day, exit_day):
    spot_entry = frame["spot"][entry_day].open
    perp_entry = frame["perp"][entry_day].open
    spot_exit = frame["spot"][exit_day].open
    perp_exit = frame["perp"][exit_day].open
    return ((spot_exit - spot_entry) - (perp_exit - perp_entry)) / spot_entry * 100


def _consecutive_losses(trades):
    worst = current = 0
    for trade in trades:
        if trade["net_pct"] <= 0:
            current += 1
            worst = max(worst, current)
        else:
            current = 0
    return worst


def _cusum(trades, baseline):
    if len(trades) < 5 or not isinstance(baseline, (int, float)):
        return None
    scale = max(abs(float(baseline)), 0.05)
    total = 0.0
    for trade in trades:
        total = max(0.0, total + (float(baseline) - trade["net_pct"]) / scale)
    return round(total, 4)


def evaluate_candidate(frame, *, symbol, start_date, registration, today=None):
    """Evaluate one candidate using only entries strictly after ``start_date``."""
    today = today or _now().date()
    start = date.fromisoformat(str(start_date))
    # The exchange's current UTC daily candle is still open.  Only completed
    # days may enter a forward trade or close one; otherwise a 00:15 refresh
    # would price exits with a partial bar.
    days = [day for day in frame["days"] if date.fromisoformat(day) < today]
    hold_days = int(registration.get("hold_days", HOLD_DAYS))
    lookback = int(registration.get("lookback_days", LOOKBACK_DAYS))
    entry_bps = float(registration.get("entry_bps_per_8h", ENTRY_BPS))
    candidate = next(
        (row for row in registration.get("candidates") or () if row.get("symbol") == symbol),
        {},
    )
    baseline = candidate.get("baseline_holdout_pct")
    if not isinstance(baseline, (int, float)):
        baseline = candidate.get("baseline_mean_pct")
    fixed = registration.get("fixed_costs") or {}
    realistic = registration.get("realistic_costs") or {}
    fixed_cost_pct = 2 * (
        float(fixed.get("spot_total_bps", FIXED_SPOT_COST_BPS))
        + float(fixed.get("perp_total_bps", FIXED_PERP_COST_BPS))
    ) / 100
    realistic_cost_pct = 2 * (
        float(realistic.get("spot_total_bps", REALISTIC_SPOT_COST_BPS))
        + float(realistic.get("perp_total_bps", REALISTIC_PERP_COST_BPS))
    ) / 100
    extra_cost_pct = max(0.0, realistic_cost_pct - fixed_cost_pct)
    threshold = entry_bps / 10_000
    rates = [frame["funding"].get(day, 0.0) for day in days]
    eligible_days = [day for day in days if date.fromisoformat(day) > start]
    coverage = (
        sum(1 for day in eligible_days if day in frame["funding"]) / len(eligible_days)
        if eligible_days else 0.0
    )
    last_day = days[-1] if days else None
    stale_days = (
        max(0, (today - date.fromisoformat(last_day)).days)
        if last_day else None
    )
    closed, opened = [], None
    index = lookback - 1
    while days and index < len(days) - 1:
        entry_index = index + 1
        entry_day = days[entry_index]
        if date.fromisoformat(entry_day) <= start:
            index += 1
            continue
        average = sum(rates[index - lookback + 1:index + 1]) / lookback
        if average < threshold:
            index += 1
            continue
        full_exit = entry_index + hold_days
        exit_index = min(full_exit, len(days) - 1)
        exit_day = days[exit_index]
        funding_pct, events = _funding_pct(frame, entry_day, exit_day)
        basis_pct = _basis_pct(frame, entry_day, exit_day)
        net_pct = funding_pct + basis_pct - fixed_cost_pct
        trade = {
            "entry": entry_day,
            "exit": exit_day,
            "days": exit_index - entry_index,
            "requested_days": hold_days,
            "funding_pct": round(funding_pct, 5),
            "basis_pct": round(basis_pct, 5),
            "fees_pct": round(fixed_cost_pct, 5),
            "net_pct": round(net_pct, 5),
            "realistic_fees_pct": round(realistic_cost_pct, 5),
            "realistic_net_pct": round(net_pct - extra_cost_pct, 5),
            "funding_events": events,
            "entry_funding_avg": round(average, 8),
        }
        if exit_index - entry_index >= hold_days:
            closed.append(trade)
            index = full_exit
            continue
        opened = {**trade, "partial": True, "days_held": exit_index - entry_index}
        break

    metrics = _metrics(closed)
    realistic_metrics = _metrics([{**trade, "net_pct": trade["realistic_net_pct"]}
                                  for trade in closed])
    drift = (
        round(metrics["mean_net_pct"] - float(baseline), 4)
        if isinstance(metrics.get("mean_net_pct"), (int, float))
        and isinstance(baseline, (int, float)) else None
    )
    database = registration.get("abort") or {}
    reasons = []
    if (metrics.get("max_drawdown_pct") or 0) > float(
            database.get("max_drawdown_pct", MAX_DRAWDOWN_PCT)):
        reasons.append("drawdown")
    if _consecutive_losses(closed) >= int(
            database.get("max_consecutive_losses", MAX_CONSECUTIVE_LOSSES)):
        reasons.append("loss_streak")
    if (len(closed) >= 3
            and isinstance(realistic_metrics.get("mean_net_pct"), (int, float))
            and realistic_metrics["mean_net_pct"] <= float(
                database.get("realistic_mean_floor_pct", 0.0))):
        reasons.append("realistic_cost_gap")
    if (drift is not None and drift <= float(
            database.get("negative_drift_pp", -DRIFT_ALERT_PP))):
        reasons.append("negative_drift")
    if stale_days is not None and stale_days > int(
            database.get("max_stale_days", STALE_DAYS)):
        reasons.append("stale_data")
    if eligible_days and coverage < float(
            database.get("min_funding_coverage", MIN_FUNDING_COVERAGE)):
        reasons.append("funding_coverage")
    cusum = _cusum(closed, baseline)
    if cusum is not None and cusum > CUSUM_LIMIT:
        reasons.append("cusum_drift")
    if not closed and opened is None:
        status = "waiting_for_start" if last_day and date.fromisoformat(last_day) <= start else "no_signal"
    elif reasons:
        status = "abort"
    elif opened is not None:
        status = "open"
    elif len(closed) < int(registration.get("min_closed_trades", MIN_CLOSED_TRADES)):
        status = "running"
    else:
        status = "evidence_ready"
    return {
        "symbol": symbol,
        "status": status,
        "last_day": last_day,
        "stale_days": stale_days,
        "funding_coverage": round(coverage, 4),
        "baseline_holdout_pct": baseline,
        "closed": metrics,
        "realistic": realistic_metrics,
        "open_position": opened,
        "drift_pp": drift,
        "cusum": cusum,
        "consecutive_losses": _consecutive_losses(closed),
        "abort_reasons": reasons,
        "trades": closed,
        "promotion_allowed": False,
    }


def review(data_dir, *, allow_fetch=False, refresh=False, now=None):
    """Run the forward test against data after the registration date."""
    registration = load_registration(data_dir)
    if registration is None:
        return {
            "status": "unregistered",
            "reason": "Keine Vorab-Registrierung unter data/forward-test/carry-registration.json.",
            "promotion_allowed": False,
        }
    moment = _now(now)
    start_date = registration.get("start_date") or registration.get("started_at", "")[:10]
    rows, errors, warnings = [], {}, {}
    if not allow_fetch:
        def fetch(_url):
            raise OSError("cache only")
    else:
        fetch = None
    for candidate in registration.get("candidates") or ():
        symbol = candidate.get("symbol")
        try:
            kwargs = {"refresh": refresh}
            if fetch is not None:
                kwargs["fetch"] = fetch
            loaded = load_market(data_dir, symbol, **kwargs)
            frame = _frame(loaded)
            if not frame["days"]:
                raise ValueError("keine ausgerichteten Tagesdaten")
            if loaded.get("fresh") is False:
                warnings[symbol] = str(loaded.get("error") or "Cache veraltet; Aktualisierung fehlgeschlagen.")
            rows.append(evaluate_candidate(
                frame, symbol=symbol, start_date=start_date,
                registration=registration, today=moment.date(),
            ))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            errors[symbol] = f"{type(exc).__name__}: {str(exc)[:180]}"
    measured = [row for row in rows if row["status"] != "waiting_for_start"]
    abort = [row["symbol"] for row in rows if row["status"] == "abort"]
    if not rows:
        status = "insufficient_data"
    elif abort:
        status = "abort"
    elif all(row["status"] in ("waiting_for_start", "no_signal") for row in rows):
        status = "waiting_for_data"
    elif all(row["status"] == "evidence_ready" for row in rows):
        status = "completed"
    else:
        status = "running"
    elapsed = max(0, (moment.date() - date.fromisoformat(start_date)).days)
    return {
        "status": status,
        "mode": "PAPER_ONLY",
        "source": "Binance funding + spot/perp daily klines (cache)",
        "started_at": registration.get("started_at"),
        "start_date": start_date,
        "elapsed_days": elapsed,
        "remaining_days": max(0, int(registration.get("horizon_days", HORIZON_DAYS)) - elapsed),
        "horizon_days": int(registration.get("horizon_days", HORIZON_DAYS)),
        "min_closed_trades": int(registration.get("min_closed_trades", MIN_CLOSED_TRADES)),
        "fixed_costs": registration.get("fixed_costs"),
        "realistic_costs": registration.get("realistic_costs"),
        "abort_rules": registration.get("abort"),
        "closed_trades": sum((row["closed"].get("trades") or 0) for row in rows),
        "open_positions": sum(1 for row in rows if row["open_position"]),
        "closed_candidates": len(measured),
        "abort_candidates": abort,
        "realistic_mean_pct": _portfolio_mean(rows, "realistic"),
        "assumed_mean_pct": _portfolio_mean(rows, "closed"),
        "drift_alerts": sum(1 for row in rows if "negative_drift" in row["abort_reasons"]),
        "candidates": rows,
        "errors": errors,
        "warnings": warnings,
        "data_fresh": not warnings,
        "promotion_allowed": False,
        "orders": 0,
        "note": (
            "Papier-Vorwärtstest ab dem Registrierungsdatum. Einträge davor "
            "werden nie nachgefüllt. Die festen 2/2-bp-Gebühren sind eine "
            "Annahme; der realistische Binance-Regular-Satz wird separat "
            "ausgewiesen. Kein Ergebnis öffnet eine Order."
        ),
    }


def _portfolio_mean(rows, field):
    values = []
    for row in rows:
        metrics = row.get(field) or {}
        value = metrics.get("mean_net_pct")
        if isinstance(value, (int, float)):
            values.append(float(value))
    return round(fmean(values), 4) if values else None


def main():
    import argparse
    import sys

    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    parser = argparse.ArgumentParser(description="Paper-Forward-Test der drei Carry-Kandidaten")
    parser.add_argument("--data-dir", type=Path, default=root / "data")
    parser.add_argument("--register", action="store_true",
                        help="Vorab-Registrierung schreiben (nur einmal)")
    parser.add_argument("--refresh", action="store_true",
                        help="Tagesdaten vor der Auswertung aktualisieren")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.register:
        payload = register(args.data_dir)
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return
    payload = review(args.data_dir, allow_fetch=args.refresh, refresh=args.refresh)
    out = write_report(args.data_dir, payload)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return
    print(f"Status {payload['status']} · {payload.get('elapsed_days')}/"
          f"{payload.get('horizon_days')} Tage · "
          f"{payload.get('closed_trades')} geschlossene Trades · "
          f"Abbruch {', '.join(payload.get('abort_candidates') or ()) or 'nein'}")
    for row in payload.get("candidates") or ():
        print(f"  {row['symbol']:<8} {row['status']:<18} "
              f"realistisch {((row.get('realistic') or {}).get('mean_net_pct'))} % · "
              f"Drift {row.get('drift_pp')} pp")
    print("Freigabe: nein (Papier-Vorwärtstest, keine Order).")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
