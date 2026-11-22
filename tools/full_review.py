"""One machine-readable summary of every research gate."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deflated_sharpe import deflated_sharpe

REPORTS = {
    "execution": "execution-reality.json",
    "rotation": "rotation-review.json",
    "rotation_risk": "rotation-risk.json",
    "benchmark": "benchmark-reset.json",
    "pairs": "pairs-review.json",
    "overnight": "overnight-reversal.json",
    "options": "options-vrp.json",
    "tone": "earnings-tone.json",
    "quality": "quality-factor.json",
    "carry": "carry-review.json",
    "funding_carry": "funding-carry.json",
    "funding_cross": "funding-cross-section.json",
    "maker_fill": "maker-fill.json",
    "maker_execution": "maker-execution.json",
    "carry_forward": "carry-forward.json",
    "pead": "pead-review.json",
    "meta_gate": "meta-label-gate.json",
    "meta_pooled": "meta-pooled.json",
    "leadlag": "leadlag-scan.json",
    "news": "news-gate.json",
    "universe": "universe-audit.json",
    "cost": "cost-report.json",
    "world": "world-latest.json",
}


def _load(directory, name):
    path = directory / name
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def summarize(directory):
    loaded = {key: _load(directory, name) for key, name in REPORTS.items()}
    rotation = loaded.get("rotation") or {}
    rotation_risk = loaded.get("rotation_risk") or {}
    benchmark = loaded.get("benchmark") or {}
    pairs = loaded.get("pairs") or {}
    overnight = loaded.get("overnight") or {}
    options = loaded.get("options") or {}
    tone = loaded.get("tone") or {}
    quality = loaded.get("quality") or {}
    carry = loaded.get("carry") or {}
    funding_carry = loaded.get("funding_carry") or {}
    funding_cross = loaded.get("funding_cross") or {}
    maker_fill = loaded.get("maker_fill") or {}
    maker_execution = loaded.get("maker_execution") or {}
    carry_forward = loaded.get("carry_forward") or {}
    pead = loaded.get("pead") or {}
    leadlag = loaded.get("leadlag") or {}
    news = loaded.get("news") or {}
    world = loaded.get("world") or {}
    universe = loaded.get("universe") or {}
    rotation_series = (rotation.get("period_returns")
                       or [row.get("period_pct", 0) / 100
                           for row in rotation.get("rows") or ()
                           if isinstance(row, dict) and row.get("period_pct") is not None])
    pead_series = [value for row in (pead.get("rows") or ()) if isinstance(row, dict)
                   for value in (row.get("excess_series") or ())]
    trials = (12 + int(pead.get("tests") or 0) + int(pairs.get("tests") or 0)
              + int(leadlag.get("tests") or 0)
              + int(overnight.get("tests") or 0)
              + int(bool(options.get("tests"))) + int(bool(tone.get("observations")))
              + int(bool(quality.get("months"))))
    rotation_deflated = deflated_sharpe(rotation_series, trials) if rotation_series else None
    pead_deflated = deflated_sharpe(pead_series, trials) if pead_series else None
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": "PAPER_ONLY",
        "gates": {
            "rotation_passes": (rotation.get("verdict") or {}).get("passes"),
            "rotation_holdout_pct": (rotation.get("holdout") or {}).get("total_pct"),
            "rotation_risk_passes": (rotation_risk.get("verdict") or {}).get("passes"),
            "rotation_risk_changes_verdict": rotation_risk.get("changes_failed_verdict"),
            "rotation_risk_drawdown_pct": (rotation_risk.get("base") or {}).get("max_drawdown_pct"),
            "rotation_deflated_probability": (rotation_deflated or {}).get("deflated_probability"),
            "benchmark_passes": (benchmark.get("verdict") or {}).get("passes"),
            "pairs_passed": len(pairs.get("passed") or ()),
            "pairs_borrow_bps": (pairs.get("params") or {}).get(
                "short_borrow_bps_per_year"),
            "overnight_status": overnight.get("status"),
            "overnight_auction_fills": overnight.get("auction_fills"),
            "overnight_passed": len(overnight.get("passed") or ()),
            "options_status": options.get("status"),
            "options_candidate": options.get("candidate"),
            "tone_status": tone.get("status"),
            "tone_candidate": tone.get("candidate"),
            "quality_status": quality.get("status"),
            "quality_candidate": quality.get("candidate"),
            "carry_vix_status": (carry.get("vix") or {}).get("status"),
            "commodity_curves": (carry.get("commodity") or {}).get("status"),
            "funding_carry_status": funding_carry.get("status"),
            "funding_carry_candidates": funding_carry.get("candidate_count"),
            "funding_cross_status": funding_cross.get("status"),
            "funding_cross_candidate": funding_cross.get("candidate"),
            "funding_cross_holdout_pct": (funding_cross.get("holdout") or {}).get("mean_net_pct"),
            "maker_fill_status": maker_fill.get("status"),
            "maker_public_within_5bp": maker_fill.get("public_within_5bp"),
            "maker_reduced_within_5bp": maker_fill.get("reduced_within_5bp"),
            "maker_candidate_count": maker_fill.get("candidate_count"),
            "maker_assumed_candidates": maker_fill.get("assumed_candidate_count"),
            "maker_realistic_candidates": maker_fill.get("realistic_candidate_count"),
            "maker_reduced_survives_realistic": maker_fill.get("reduced_survives_realistic"),
            "maker_pair_skew_ms": ((maker_fill.get("scenarios") or {}).get("realistic") or {}).get("maker", {}).get("alignment", {}).get("worst_p95_ms"),
            "maker_same_moment": ((maker_fill.get("scenarios") or {}).get("realistic") or {}).get("maker", {}).get("alignment", {}).get("same_moment"),
            "maker_legs_within_5bp": maker_execution.get("legs_within_5bp"),
            "carry_forward_status": carry_forward.get("status"),
            "carry_forward_closed": carry_forward.get("closed_trades"),
            "carry_forward_abort": len(carry_forward.get("abort_candidates") or ()),
            "carry_forward_realistic_mean_pct": carry_forward.get("realistic_mean_pct"),
            "pead_candidate": (pead.get("pooled") or {}).get("candidate"),
            "pead_exploratory_candidate": (pead.get("pooled") or {}).get("exploratory_candidate"),
            "pead_holdout_positive": len(pead.get("holdout_positive") or ()),
            "pead_placebo_p": ((pead.get("robustness") or {}).get("placebo") or {}).get("p_value"),
            "pead_non_overlap_mean": (((pead.get("robustness") or {}).get("non_overlapping") or {}).get("excess") or {}).get("mean_pct"),
            "pead_survives": (pead.get("robustness") or {}).get("survives"),
            "pead_deflated_probability": (pead_deflated or {}).get("deflated_probability"),
            "meta_gate_improved": (loaded.get("meta_gate") or {}).get("improved"),
            "meta_pooled_improved": len((loaded.get("meta_pooled") or {}).get("improved") or ()),
            "leadlag_passed": len(leadlag.get("passed") or ()),
            "news_evaluated": news.get("evaluated"),
            "news_blocked_total": sum(row.get("blocked", 0) for row in news.get("rows", ())),
            "world_qualified": len(world.get("qualified") or ()),
            "world_watchlist": len(world.get("watchlist") or ()),
            "fx_calendar_issues": (world.get("execution") or {}).get("calendar_issue_count"),
            "survivorship_complete": universe.get("survivorship_complete"),
            "delisted_registered": universe.get("delisted_registered"),
        },
        "multiple_testing": {"trials_counted": trials,
                             "rotation": rotation_deflated, "pead": pead_deflated},
        "missing_reports": [key for key, value in loaded.items() if value is None],
        "promotion_allowed": False,
        "note": ("Alle Tore sind Prüfungen. Kein einzelnes positives Ergebnis "
                 "öffnet die 5-Gate-Schleuse; der Modus bleibt PAPER_ONLY."),
    }


def main():
    parser = argparse.ArgumentParser(description="Gesamtübersicht aller Prüfungen")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    directory = args.data_dir / "backtests"
    payload = summarize(directory)
    out = directory / "research-summary.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    for key, value in payload["gates"].items():
        print(f"  {key:<28}{value}")
    if payload["missing_reports"]:
        print("  fehlend: " + ", ".join(payload["missing_reports"]))
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
