"""Pre-registered paper forward test with drift monitoring.

A backtest cannot become a forward test by waiting.  The start date, horizon,
minimum number of closed round trips and the baseline are written *before* the
first counted trade.  Each status call then reports only what the local paper
ledger proves:

* closed trades and realised P&L (FIFO, fees included),
* elapsed calendar time and the remaining horizon,
* realised return against the pre-registered backtest expectation,
* a drawdown alert and a CUSUM on per-trade P&L.

The status never promotes a policy.  ``promotion_allowed`` is always false; a
complete test is evidence for a review, not permission to trade.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import fmean, pstdev

REGISTRATION_NAME = "registration.json"
DEFAULT_HORIZON_MONTHS = 6
DEFAULT_MIN_TRADES = 30
MAX_DRAWDOWN_PCT = 20.0
CUSUM_LIMIT = 3.0


def _now(now=None):
    return now or datetime.now(UTC)


def registration_path(data_dir):
    return Path(data_dir) / "forward-test" / REGISTRATION_NAME


def register(data_dir, *, horizon_months=DEFAULT_HORIZON_MONTHS,
             min_trades=DEFAULT_MIN_TRADES, baseline=None, started_at=None,
             policies=None, capital_eur=100.0):
    """Write the pre-registration once; an existing file is returned unchanged."""
    path = registration_path(data_dir)
    if path.exists():
        return load_registration(data_dir)
    payload = {
        "version": 1,
        "started_at": (started_at or _now()).isoformat(timespec="seconds"),
        "horizon_months": int(horizon_months),
        "min_trades": int(min_trades),
        "capital_eur": float(capital_eur),
        "baseline": baseline or {},
        "policies": policies or [{"id": "paper_multi_live",
                                  "database": "paper-multi-live.db",
                                  "table": "trades"}],
        "note": ("Vorab registriert. Der Status darf die Politik nicht freigeben; "
                 "ein Abschluss ist Evidenz für eine Prüfung, kein Ordersignal."),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(path)
    return payload


def load_registration(data_dir):
    try:
        return json.loads(registration_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _as_datetime(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).strip().replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def collect_trades(database, *, table="trades", since=None):
    path = Path(database)
    if not path.exists():
        return []
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(f"SELECT * FROM {table} ORDER BY created_at").fetchall()
    except sqlite3.Error:
        return []
    out = []
    for row in rows:
        moment = _as_datetime(row["created_at"])
        if moment is None or (since is not None and moment < since):
            continue
        try:
            out.append({"side": str(row["side"]).upper(),
                        "market": str(row["market"]),
                        "quantity": float(row["quantity"]),
                        "price": float(row["price_quote"]),
                        "amount": float(row["amount_quote"]),
                        "fee": float(row["fee_quote"] or 0.0),
                        "fx": float(row["fx_eur"] or 1.0),
                        "created_at": moment})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def fifo_realized(trades):
    """Realised EUR P&L per closed sell, matching buy lots FIFO."""
    lots, realized = defaultdict(list), []
    for trade in sorted(trades, key=lambda row: row["created_at"]):
        market, quantity = trade["market"], trade["quantity"]
        if quantity <= 0:
            continue
        fx, fee = trade["fx"], trade["fee"] * trade["fx"]
        if trade["side"] == "BUY":
            unit = (trade["amount"] * fx + fee) / quantity
            lots[market].append([quantity, unit, trade["created_at"]])
            continue
        if trade["side"] != "SELL":
            continue
        remaining = quantity
        proceeds_unit = (trade["amount"] * fx - fee) / quantity
        cost = 0.0
        while remaining > 1e-12 and lots[market]:
            lot = lots[market][0]
            matched = min(remaining, lot[0])
            cost += matched * lot[1]
            lot[0] -= matched
            remaining -= matched
            if lot[0] <= 1e-12:
                lots[market].pop(0)
        matched_quantity = quantity - remaining
        if matched_quantity <= 0:
            continue
        realized.append({"market": market, "quantity": matched_quantity,
                         "pnl_eur": round(matched_quantity * proceeds_unit - cost, 8),
                         "closed_at": trade["created_at"]})
    return realized


def _drawdown(pnls, capital):
    cumulative, peak, worst = 0.0, 0.0, 0.0
    for value in pnls:
        cumulative += value
        peak = max(peak, cumulative)
        worst = max(worst, peak - cumulative)
    return round(worst / capital * 100, 4) if capital > 0 else None


def evaluate(registration, trades, *, now=None):
    now = _now(now)
    started = _as_datetime(registration.get("started_at")) or now
    elapsed_days = max(0, (now - started).days)
    horizon_days = int(registration.get("horizon_months", DEFAULT_HORIZON_MONTHS) * 30.44)
    realized = fifo_realized(trades)
    pnls = [row["pnl_eur"] for row in realized]
    capital = float(registration.get("capital_eur") or 100.0)
    total_pnl = round(sum(pnls), 4)
    realized_pct = round(total_pnl / capital * 100, 4) if capital > 0 else None
    baseline = registration.get("baseline") or {}
    monthly = baseline.get("mean_monthly_pct")
    elapsed_months = elapsed_days / 30.44
    expected_pct = (round(((1 + float(monthly) / 100) ** elapsed_months - 1) * 100, 4)
                    if isinstance(monthly, (int, float)) else None)
    drift = (round(realized_pct - expected_pct, 4)
             if realized_pct is not None and expected_pct is not None else None)
    drawdown = _drawdown(pnls, capital)
    if len(pnls) >= 5 and pstdev(pnls) > 0:
        mean = fmean(pnls)
        deviation = pstdev(pnls)
        cusum = 0.0
        for value in pnls:
            cusum = max(0.0, cusum + (value - mean) / deviation)
        cusum = round(cusum, 4)
    else:
        cusum = None
    minimum = int(registration.get("min_trades", DEFAULT_MIN_TRADES))
    if drawdown is not None and drawdown > MAX_DRAWDOWN_PCT:
        status = "drift_alert"
    elif elapsed_days >= horizon_days and len(pnls) >= minimum:
        status = "completed"
    elif elapsed_days >= horizon_days:
        status = "failed_min_trades"
    elif len(pnls) < minimum:
        status = "insufficient_trades"
    else:
        status = "running"
    return {
        "status": status, "started_at": started.isoformat(timespec="seconds"),
        "now": now.isoformat(timespec="seconds"),
        "elapsed_days": elapsed_days, "horizon_days": horizon_days,
        "remaining_days": max(0, horizon_days - elapsed_days),
        "closed_trades": len(pnls), "min_trades": minimum,
        "total_pnl_eur": total_pnl, "realized_pct": realized_pct,
        "expected_pct": expected_pct, "drift_pct": drift,
        "max_drawdown_pct": drawdown, "cusum": cusum,
        "cusum_alert": bool(cusum is not None and cusum > CUSUM_LIMIT),
        "promotion_allowed": False,
        "note": ("Papier-Ledger, FIFO, Gebühren enthalten. Offene Positionen sind "
                 "nicht mitgezählt; ein Abschluss ist keine Echtgeld-Freigabe."),
    }


def status(data_dir, *, now=None, database=None):
    registration = load_registration(data_dir)
    if registration is None:
        return {"status": "unregistered",
                "reason": "Keine Vorab-Registrierung unter data/forward-test/registration.json."}
    policy = (registration.get("policies") or [{}])[0]
    path = database or (Path(data_dir) / str(policy.get("database") or "paper-multi-live.db"))
    since = _as_datetime(registration.get("started_at"))
    trades = collect_trades(path, table=str(policy.get("table") or "trades"), since=since)
    return {**evaluate(registration, trades, now=now),
            "database": str(path)}


def main():
    import argparse
    import sys

    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    parser = argparse.ArgumentParser(description="6–12-Monats-Papier-Vorwärtstest")
    parser.add_argument("--data-dir", type=Path, default=root / "data")
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--months", type=int, default=DEFAULT_HORIZON_MONTHS)
    parser.add_argument("--min-trades", type=int, default=DEFAULT_MIN_TRADES)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.register:
        baseline = {}
        report = args.data_dir / "backtests" / "anchored-latest.json"
        try:
            payload = json.loads(report.read_text(encoding="utf-8"))
            portfolio = payload.get("portfolio") or {}
            baseline = {"source": "anchored-latest.json",
                        "mean_monthly_pct": portfolio.get("mean_monthly_pct"),
                        "cagr_pct": portfolio.get("cagr_pct"),
                        "max_drawdown_pct": portfolio.get("max_drawdown_pct")}
        except (OSError, ValueError):
            baseline = {"source": "missing"}
        registration = register(args.data_dir, horizon_months=args.months,
                                min_trades=args.min_trades, baseline=baseline)
        print(json.dumps(registration, ensure_ascii=False, indent=1))
        return
    payload = status(args.data_dir)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return
    if payload["status"] == "unregistered":
        print(payload["reason"])
        return
    print(f"Status {payload['status']} · {payload['elapsed_days']}/{payload['horizon_days']} Tage · "
          f"{payload['closed_trades']}/{payload['min_trades']} geschlossene Trades")
    print(f"Realisiert {payload['realized_pct']} % · erwartet {payload['expected_pct']} % · "
          f"Drift {payload['drift_pct']} pp · DD {payload['max_drawdown_pct']} %")
    print("Freigabe: nein (Papier-Vorwärtstest kann keine Order freigeben).")


if __name__ == "__main__":
    main()
