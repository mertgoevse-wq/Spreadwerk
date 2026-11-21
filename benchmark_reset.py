"""Reset the benchmark: same beta, same volatility and several horizons.

A policy that returns 14 % while its passive benchmark returns 222 % is not a
success, but neither is comparing a 60 %-invested policy with a 100 %-invested
index.  This module reports three fairer references on identical months:

* **passive** — the benchmark as reported,
* **same beta** — ``beta * passive`` with the remainder in cash,
* **vol matched** — passive scaled to the policy's realised volatility.

Every comparison is repeated over the full sample and the last 60, 36 and 12
months.  The result is a description, not a promotion: no benchmark change can
turn a negative excess return into an edge.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import fmean, pstdev

from probability import paired_edge_probability

HORIZONS = (("all", None), ("5y", 60), ("3y", 36), ("1y", 12))
MIN_MONTHS = 12


def monthly_rows(report):
    """Read the anchored report's chronological monthly rows."""
    portfolio = report.get("portfolio") or {}
    rows = portfolio.get("monthly") or report.get("monthly") or []
    out = []
    for row in rows:
        try:
            out.append({"month": str(row.get("month") or ""),
                        "strategy": float(row["strategy"]),
                        "passive": float(row["passive"])})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def beta(policy, benchmark):
    if len(policy) != len(benchmark) or len(policy) < 3:
        return None
    mean_policy, mean_benchmark = fmean(policy), fmean(benchmark)
    variance = sum((value - mean_benchmark) ** 2 for value in benchmark)
    if variance <= 0:
        return None
    return sum((a - mean_policy) * (b - mean_benchmark)
               for a, b in zip(policy, benchmark)) / variance


def _metrics(returns):
    if not returns:
        return None
    equity, peak, drawdown = 1.0, 1.0, 0.0
    for value in returns:
        equity *= 1 + value
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    years = len(returns) / 12
    cagr = (equity ** (1 / years) - 1) * 100 if years > 0 and equity > 0 else None
    deviation = pstdev(returns) * math.sqrt(12) * 100 if len(returns) > 1 else None
    return {"months": len(returns), "total_pct": round((equity - 1) * 100, 4),
            "cagr_pct": round(cagr, 4) if cagr is not None else None,
            "volatility_pct": round(deviation, 4) if deviation is not None else None,
            "max_drawdown_pct": round(drawdown * 100, 4),
            "mean_monthly_pct": round(fmean(returns) * 100, 4),
            "worst_month_pct": round(min(returns) * 100, 4)}


def _scale(reference, factor):
    return [factor * value for value in reference]


def compare(rows, *, months=None):
    if months:
        rows = rows[-int(months):]
    if len(rows) < MIN_MONTHS:
        return None
    policy = [row["strategy"] for row in rows]
    passive = [row["passive"] for row in rows]
    fitted_beta = beta(policy, passive)
    policy_vol, passive_vol = pstdev(policy), pstdev(passive)
    vol_scale = min(1.0, policy_vol / passive_vol) if passive_vol > 0 else 0.0
    beta_scale = max(0.0, min(1.0, fitted_beta)) if fitted_beta is not None else 0.0
    references = {
        "passive": passive,
        "same_beta": _scale(passive, beta_scale),
        "vol_matched": _scale(passive, vol_scale),
    }
    block = {"months": len(rows), "beta": round(fitted_beta, 4) if fitted_beta is not None else None,
             "vol_scale": round(vol_scale, 4),
             "policy": _metrics(policy)}
    for name, series in references.items():
        block[name] = _metrics(series)
        block[f"excess_vs_{name}_pct"] = round(block["policy"]["total_pct"]
                                               - block[name]["total_pct"], 4)
        block[f"probability_edge_vs_{name}"] = paired_edge_probability(policy, series, block=3)
    return block


def reset(report):
    rows = monthly_rows(report)
    if len(rows) < MIN_MONTHS:
        return {"status": "insufficient_data", "months": len(rows),
                "reason": "Zu wenige Monate im Bericht."}
    horizons = {}
    for name, months in HORIZONS:
        block = compare(rows, months=months)
        if block is not None:
            horizons[name] = block
    full = horizons.get("all") or {}
    verdict = {
        "beats_passive": (full.get("excess_vs_passive_pct") or 0) > 0,
        "beats_same_beta": (full.get("excess_vs_same_beta_pct") or 0) > 0,
        "beats_vol_matched": (full.get("excess_vs_vol_matched_pct") or 0) > 0,
        "positive_1y": (horizons.get("1y", {}).get("policy", {}).get("total_pct") or 0) > 0,
    }
    verdict["passes"] = bool(all(verdict[key] for key in
                                 ("beats_passive", "beats_same_beta", "beats_vol_matched")))
    return {"status": "ok", "mode": "PAPER_ONLY", "months": len(rows),
            "first": rows[0]["month"], "last": rows[-1]["month"],
            "horizons": horizons, "verdict": verdict,
            "note": ("Gleiche Monate, gleiche Kosten. Der Beta- und Vol-Vergleich "
                     "entfernt nur Exposure-Unterschiede, nicht die Auswahlgüte.")}


def load_report(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main():
    import argparse
    import sys

    root = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Benchmark- und Horizont-Reset")
    parser.add_argument("--data-dir", type=Path, default=root / "data")
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args()
    source = args.report or args.data_dir / "backtests" / "anchored-latest.json"
    payload = reset(load_report(source))
    out = args.data_dir / "backtests" / "benchmark-reset.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    if payload["status"] != "ok":
        print(payload.get("reason"))
        return
    full = payload["horizons"]["all"]
    print(f"{payload['months']} Monate · Beta {full['beta']} · Vol-Skala {full['vol_scale']}")
    for name in ("passive", "same_beta", "vol_matched"):
        print(f"  {name:<12} {full[name]['total_pct']:>9.2f}%  "
              f"CAGR {full[name]['cagr_pct']:>6.2f}%  DD {full[name]['max_drawdown_pct']:>5.1f}%  "
              f"Exzess {full['excess_vs_' + name + '_pct']:>8.2f} pp")
    verdict = payload["verdict"]
    print(f"Bestehen: Passiv {verdict['beats_passive']} · Same-Beta {verdict['beats_same_beta']} "
          f"· Vol-Matched {verdict['beats_vol_matched']} · 1-Jahres positiv {verdict['positive_1y']}")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
