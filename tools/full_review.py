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

REPORTS = {
    "execution": "execution-reality.json",
    "rotation": "rotation-review.json",
    "benchmark": "benchmark-reset.json",
    "pairs": "pairs-review.json",
    "carry": "carry-review.json",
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
    benchmark = loaded.get("benchmark") or {}
    pairs = loaded.get("pairs") or {}
    carry = loaded.get("carry") or {}
    pead = loaded.get("pead") or {}
    leadlag = loaded.get("leadlag") or {}
    news = loaded.get("news") or {}
    world = loaded.get("world") or {}
    universe = loaded.get("universe") or {}
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": "PAPER_ONLY",
        "gates": {
            "rotation_passes": (rotation.get("verdict") or {}).get("passes"),
            "rotation_holdout_pct": (rotation.get("holdout") or {}).get("total_pct"),
            "benchmark_passes": (benchmark.get("verdict") or {}).get("passes"),
            "pairs_passed": len(pairs.get("passed") or ()),
            "carry_vix_status": (carry.get("vix") or {}).get("status"),
            "commodity_curves": (carry.get("commodity") or {}).get("status"),
            "pead_candidate": (pead.get("pooled") or {}).get("candidate"),
            "pead_holdout_positive": len(pead.get("holdout_positive") or ()),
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
