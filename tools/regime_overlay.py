"""Portfolio overlay: volatility target, drawdown stop, fractional Kelly.

The anchored policy already chooses a family every month.  This overlay only
changes *how much* of the paper account is exposed, using information from the
months that have already closed:

* scale exposure to a 10 % annual volatility target, never above 1x,
* go to cash after a 20 % drawdown until the trailing quarter turns positive,
* compare a half-Kelly variant using a trailing 24-month mean and variance,
* charge 10 bp for every change in exposure.

No leverage, no shorting and no order.  The overlay can reduce risk; it cannot
create return that the underlying policy does not have.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from math import sqrt
from pathlib import Path
from statistics import fmean, pstdev

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from probability import block_bootstrap_probability  # noqa: E402

TARGET_VOL = 0.10
VOL_WINDOW = 6
DD_LIMIT = 0.20
TURNOVER_BPS = 10.0
KELLY_WINDOW = 24
KELLY_CAP = 0.50
KELLY_FLOOR = 0.20


def _metrics(values):
    if not values:
        return None
    equity, peak, drawdown = 1.0, 1.0, 0.0
    for value in values:
        equity *= 1 + value
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    years = len(values) / 12
    cagr = (equity ** (1 / years) - 1) * 100 if years > 0 and equity > 0 else None
    return {"months": len(values), "total_pct": round((equity - 1) * 100, 4),
            "cagr_pct": round(cagr, 4) if cagr is not None else None,
            "max_drawdown_pct": round(drawdown * 100, 4),
            "worst_month_pct": round(min(values) * 100, 4),
            "probability_positive": block_bootstrap_probability(values, block=3)}


def overlay(monthly, *, target_vol=TARGET_VOL, vol_window=VOL_WINDOW,
            dd_limit=DD_LIMIT, turnover_bps=TURNOVER_BPS):
    """Apply the overlay; ``monthly`` is a chronological list of returns."""
    if len(monthly) < 3:
        return None
    base_equity, overlay_equity, peak, previous_scale = 1.0, 1.0, 1.0, 0.0
    rows, scaled, stopped = [], [], False
    for index, value in enumerate(monthly):
        history = monthly[max(0, index - vol_window):index]
        scale = 1.0
        if len(history) >= 3:
            realized = pstdev(history) * sqrt(12)
            if realized > 0:
                scale = min(1.0, target_vol / realized)
            scale = max(0.2, scale)
        if stopped:
            scale = 0.0
        cost = turnover_bps / 10_000 * abs(scale - previous_scale)
        net = scale * value - cost
        base_equity *= 1 + value
        overlay_equity *= 1 + net
        peak = max(peak, overlay_equity)
        drawdown = 1 - overlay_equity / peak
        if drawdown >= dd_limit:
            stopped = True
        elif stopped and len(history) >= 3 and fmean(history[-3:]) > 0:
            stopped = False
        previous_scale = scale
        scaled.append(net)
        rows.append({"month": index, "base": round(value, 6), "scale": round(scale, 4),
                     "cost": round(cost, 6), "overlay": round(net, 6),
                     "drawdown": round(drawdown * 100, 4), "cash": scale == 0.0})
    return {"rows": rows, "scaled": scaled,
            "base": _metrics(monthly), "overlay": _metrics(scaled),
            "average_scale": round(fmean(row["scale"] for row in rows), 4),
            "cash_months": sum(1 for row in rows if row["cash"]),
            "turnover_cost_pct": round(sum(row["cost"] for row in rows) * 100, 4)}


def kelly_overlay(monthly, *, window=KELLY_WINDOW, cap=KELLY_CAP, floor=KELLY_FLOOR):
    """Half-Kelly on a trailing window, capped and never above 1x."""
    if len(monthly) < 12:
        return None
    scaled, scales = [], []
    for index, value in enumerate(monthly):
        history = monthly[max(0, index - window):index]
        scale = 1.0
        if len(history) >= 12:
            variance = pstdev(history) ** 2
            kelly = fmean(history) / variance if variance > 0 else 0.0
            scale = max(0.0, min(1.0, cap, kelly * 0.5))
            if scale and scale < floor:
                scale = floor
        scales.append(scale)
        scaled.append(scale * value)
    return {"scaled": scaled, "metrics": _metrics(scaled),
            "average_scale": round(fmean(scales), 4)}


def run(report):
    monthly = report.get("portfolio", {}).get("monthly") or []
    values = [float(row["strategy"]) for row in monthly if "strategy" in row]
    if len(values) < 12:
        raise SystemExit("Zu wenige Monate im anchored-Bericht.")
    result = overlay(values)
    kelly = kelly_overlay(values)
    if result is None or kelly is None:
        raise SystemExit("Overlay konnte nicht berechnet werden.")
    sensitivity = {}
    for target in (10, 6, 4):
        variant = overlay(values, target_vol=target / 100)
        if variant:
            sensitivity[f"{target}_pct"] = {
                **variant["overlay"], "average_scale": variant["average_scale"],
                "cash_months": variant["cash_months"],
                "turnover_cost_pct": variant["turnover_cost_pct"],
            }
    return {
        "mode": "PAPER_ONLY", "source": "anchored-latest.json, Portfolio-Monatsrenditen",
        "target_vol_pct": TARGET_VOL * 100, "vol_window_months": VOL_WINDOW,
        "drawdown_limit_pct": DD_LIMIT * 100, "turnover_bps": TURNOVER_BPS,
        "kelly": {"window_months": KELLY_WINDOW, "cap": KELLY_CAP,
                  "average_scale": kelly["average_scale"], **kelly["metrics"]},
        "sensitivity": sensitivity,
        "base": result["base"], "overlay": result["overlay"],
        "average_scale": result["average_scale"], "cash_months": result["cash_months"],
        "turnover_cost_pct": result["turnover_cost_pct"],
        "months": [{"month": monthly[index].get("month"),
                    **{key: row[key] for key in ("scale", "overlay", "drawdown", "cash")}}
                   for index, row in enumerate(result["rows"])],
        "note": ("Das Overlay skaliert nur die Exposition der bereits gewählten "
                 "Papierstrategie. Liegt das Volatilitätsziel über der realisierten "
                 "Volatilität, bleibt die Exposition bei 1x; die Sensitivität zeigt "
                 "kleinere Ziele. Es erzeugt keinen Vorteil und keine Order."),
    }


def main():
    parser = argparse.ArgumentParser(description="Volatilitätsziel, Drawdown-Stopp und Fractional Kelly")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args()
    path = args.report or args.data_dir / "backtests" / "anchored-latest.json"
    payload = run(json.loads(path.read_text(encoding="utf-8")))
    out = args.data_dir / "backtests" / "regime-overlay.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    for name in ("base", "overlay", "kelly"):
        row = payload[name]
        print(f"{name:<8}{row['total_pct']:>9.2f} %  CAGR {row['cagr_pct']:>6.2f} %  "
              f"DD {row['max_drawdown_pct']:>5.1f} %  P+ {row['probability_positive']}")
    print(f"Ø-Exposition {payload['average_scale']:.2f} · Cashmonate {payload['cash_months']} "
          f"· Umschichtungskosten {payload['turnover_cost_pct']:.2f} %")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
