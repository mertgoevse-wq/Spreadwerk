"""How many independent strategy sleeves are worth funding?

The question is not "how many bots can run".  Adding a sleeve only helps if its
return is positive after costs and it is not a copy of what is already there.
This module reads the fixed-family monthly returns from the anchored report,
measures their correlation and applies the equal-correlation approximation

    IR(N) = SR * sqrt(N / (1 + (N - 1) * rho))

to find where another sleeve stops adding risk-adjusted return.  The capital
plan then splits a chosen budget across the selected sleeves, keeps a cash
reserve and never invents a sleeve without positive out-of-sample evidence.

Nothing here places an order.  A roster is a paper allocation, not a promise.
"""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from math import sqrt
from pathlib import Path
from statistics import fmean, pstdev

MIN_MONTHS = 60
MIN_IMPROVEMENT = 0.03
CASH_RESERVE = 0.20
MIN_TICKET_EUR = 1.0
# A fresh checkout has no ignored data/ report.  This committed snapshot keeps
# the sizing card reproducible and is labelled as a snapshot in the UI.
SNAPSHOT_PATH = Path(__file__).resolve().parent / "docs" / "bot_roster_snapshot.json"

# The models are trained on BTC/EUR and headlines, not on the 56 world markets.
# They review a sleeve in the lab, but they must not silently size or veto an
# order for a market they have never seen.
REVIEW_PATHS = {
    "supertrend": ("lightgbm", "lstm", "ppo", "finbert"),
    "momentum": ("lightgbm", "lstm", "ppo", "finbert"),
    "dual_momentum": ("lightgbm", "lstm", "ppo", "finbert"),
    "macd": ("lightgbm", "lstm", "ppo", "finbert"),
    "breakout": ("lightgbm", "lstm", "ppo", "finbert"),
    "squeeze_breakout": ("lightgbm", "lstm", "ppo", "finbert"),
    "bollinger": ("lightgbm", "lstm", "finbert"),
    "rsi_reversion": ("lightgbm", "lstm", "finbert"),
    "rsi_trend": ("lightgbm", "lstm", "finbert"),
    "mean_reversion": ("lightgbm", "lstm", "finbert"),
}
DEFAULT_REVIEW = ("lightgbm", "finbert")


def _pearson(left, right):
    if len(left) != len(right) or len(left) < 3:
        return None
    mean_left, mean_right = fmean(left), fmean(right)
    covariance = sum((a - mean_left) * (b - mean_right) for a, b in zip(left, right))
    deviation = sqrt(sum((a - mean_left) ** 2 for a in left)
                     * sum((b - mean_right) ** 2 for b in right))
    return covariance / deviation if deviation else None


def _sharpe(values):
    deviation = pstdev(values)
    return fmean(values) / deviation * sqrt(12) if deviation else 0.0


def _drawdown(values):
    equity, peak, worst = 1.0, 1.0, 0.0
    for value in values:
        equity *= 1 + value
        peak = max(peak, equity)
        worst = max(worst, 1 - equity / peak)
    return worst


def _model_wiring(bots, families):
    """Attach the lab models that review each family, without granting orders."""
    models = []
    for bot in bots or ():
        if bot.get("kind") not in ("weights", "prompt_adapter") or not bot.get("key"):
            continue
        models.append({"key": bot["key"], "label": bot.get("label") or bot["key"],
                       "artifact_exists": bool(bot.get("artifact_exists"))})
    if not models:
        return None
    available = {model["key"] for model in models}
    paths = {family: [key for key in REVIEW_PATHS.get(family, DEFAULT_REVIEW)
                      if key in available]
             for family in families}
    used = {key for keys in paths.values() for key in keys}
    models = [model for model in models if model["key"] in used]
    return {
        "mode": "advisory_only",
        "note": ("Die KI-Modelle sind auf BTC/EUR und Schlagzeilen trainiert. Sie prüfen "
                 "die Sleeves im Labor, haben aber kein Orderrecht für die 56 Weltmärkte; "
                 "dafür fehlt ein Training pro Markt."),
        "models": models,
        "families": paths,
    }


def compute(report, *, budget_eur=100.0, cash_reserve=CASH_RESERVE,
            min_ticket=MIN_TICKET_EUR, bots=None):
    """Return a roster with the optimal number of funded sleeves."""
    history = report.get("fixed_monthly") or {}
    by_family = {}
    for family, rows in history.items():
        series = {str(month): float(value) for month, value in rows
                  if isinstance(value, (int, float))}
        if len(series) >= MIN_MONTHS:
            by_family[family] = series
    if len(by_family) < 2:
        return {"optimal_count": 0, "selected": [], "reason": "Zu wenige Familien."}
    months = sorted(set.intersection(*(set(series) for series in by_family.values())))
    if len(months) < MIN_MONTHS:
        return {"optimal_count": 0, "selected": [], "reason": "Zu wenige gemeinsame Monate."}
    returns = {family: [series[month] for month in months]
               for family, series in by_family.items()}
    summaries = report.get("fixed_families") or {}
    candidates = {}
    for family, values in returns.items():
        summary = summaries.get(family) or {}
        if fmean(values) <= 0:
            continue
        candidates[family] = {
            "family": family, "values": values,
            "sharpe": round(_sharpe(values), 4),
            "cagr_pct": summary.get("cagr_pct"),
            "max_drawdown_pct": summary.get("max_drawdown_pct"),
            "probability_positive": summary.get("probability_positive"),
        }
    if not candidates:
        return {"optimal_count": 0, "selected": [], "reason": "Keine Familie mit positivem Mittel."}

    names = list(candidates)
    correlations = []
    for index, left in enumerate(names):
        for right in names[index + 1:]:
            value = _pearson(candidates[left]["values"], candidates[right]["values"])
            if value is not None:
                correlations.append(value)
    average = fmean(correlations) if correlations else 0.0
    count = len(names)
    denominator = 1 + (count - 1) * average
    effective = count / denominator if denominator > 0 else float(count)

    ordered = sorted(names, key=lambda name: candidates[name]["sharpe"], reverse=True)
    selected, steps = [], []
    best = None
    for family in ordered:
        trial = selected + [family]
        values = [fmean(row) for row in zip(*(candidates[name]["values"] for name in trial))]
        sharpe = _sharpe(values)
        improvement = sharpe - (best if best is not None else 0.0)
        steps.append({"family": family, "trial_count": len(trial),
                      "sharpe": round(sharpe, 4), "improvement": round(improvement, 4)})
        if best is None or improvement >= MIN_IMPROVEMENT:
            selected, best = trial, sharpe
    if not selected:
        selected = [ordered[0]]
        best = candidates[ordered[0]]["sharpe"]

    investable = max(0.0, float(budget_eur) * (1 - float(cash_reserve)))
    affordable = int(investable // float(min_ticket)) if min_ticket > 0 else len(selected)
    if affordable < len(selected):
        selected = selected[:max(1, affordable)]
    amount = round(investable / len(selected), 2) if selected else 0.0
    wiring = _model_wiring(bots, list(candidates))
    paths = (wiring or {}).get("families", {})
    rows = []
    for family in selected:
        row = candidates[family]
        rows.append({
            "family": family, "amount_eur": amount,
            "weight_pct": round(amount / float(budget_eur) * 100, 2) if budget_eur else None,
            "sharpe": row["sharpe"], "cagr_pct": row["cagr_pct"],
            "max_drawdown_pct": row["max_drawdown_pct"],
            "probability_positive": row["probability_positive"],
            "review_models": list(paths.get(family, ())),
        })
    roster = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "basis": f"{len(months)} gemeinsame Monate aus {report.get('data', {}).get('markets', '?')} Märkten",
        "budget_eur": float(budget_eur), "cash_reserve_pct": round(float(cash_reserve) * 100, 2),
        "cash_eur": round(float(budget_eur) - amount * len(selected), 2),
        "universe_families": len(by_family), "qualified_families": len(candidates),
        "average_correlation": round(average, 4),
        "effective_breadth": round(effective, 3),
        "optimal_count": len(selected),
        "selected": rows,
        "greedy_steps": steps,
        "note": ("Optimale Sleeve-Zahl aus Korrelation und marginalem Sharpe; "
                 "kein Echtgeldauftrag. Eine positive Vergangenheit ist kein Versprechen."),
    }
    if wiring:
        roster["model_wiring"] = wiring
    return roster


def _read(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _recompute(data_dir, budget_eur=100.0):
    """Rebuild the roster from the anchored report when the live file is gone."""
    report = _read(Path(data_dir) / "backtests" / "anchored-latest.json")
    if not report:
        return None
    try:
        from bot_inventory import inventory
        bots = inventory(data_dir).get("bots")
    except Exception:
        bots = None
    roster = compute(report, budget_eur=budget_eur, bots=bots)
    if not roster.get("optimal_count"):
        return None
    return {**roster, "source": "recomputed_from_report"}


def load_sizing(data_dir):
    """Read the live roster, rebuild it from the report, or use the snapshot."""
    live = _read(Path(data_dir) / "models" / "bot_roster.json")
    if live:
        return {**live, "source": live.get("source") or "local_report"}
    rebuilt = _recompute(data_dir)
    if rebuilt:
        return rebuilt
    snapshot = _read(SNAPSHOT_PATH)
    return {**snapshot, "source": "committed_snapshot"} if snapshot else None


def main():
    parser = argparse.ArgumentParser(description="Optimale Bot-/Sleeve-Zahl und Papieraufteilung")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--budget", type=float, default=100.0)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    report_path = args.report or args.data_dir / "backtests" / "anchored-latest.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    from bot_inventory import inventory
    roster = compute(report, budget_eur=args.budget, bots=inventory(args.data_dir).get("bots"))
    roster["source"] = "local_report"
    out = args.out or args.data_dir / "models" / "bot_roster.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(roster, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    print(f"Optimale Sleeves: {roster['optimal_count']} von {roster.get('qualified_families', 0)} "
          f"positiven Familien · Ø-Korrelation {roster.get('average_correlation')} "
          f"· effektive Breite {roster.get('effective_breadth')}")
    for row in roster.get("selected", ()):
        print(f"  {row['family']:<18}{row['amount_eur']:>7.2f} €  "
              f"Sharpe {row['sharpe']:.2f}  CAGR {row['cagr_pct']} %  "
              f"DD {row['max_drawdown_pct']} %")
    print(f"Reserve: {roster.get('cash_eur')} € · Bericht: {out}")


if __name__ == "__main__":
    main()
