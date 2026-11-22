"""Run the reproducible research gates and write one compact summary.

The one-click autopilot uses this instead of a shell pipeline.  It reuses the
same prepared dataset for every gate, keeps each report atomic, and never
touches an order path.  A missing optional source (PEAD cache, news archive,
delisted registry) is reported as a limitation, not invented.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from carry import report as carry_report  # noqa: E402
from carry_forward import review as carry_forward_review  # noqa: E402
from cost_calibration import apply_to_execution, report as cost_report  # noqa: E402
from earnings_tone import review as earnings_tone_review  # noqa: E402
from funding_carry import SYMBOLS as FUNDING_SYMBOLS, review as funding_carry_review  # noqa: E402
from funding_cross_section import review_cross_section  # noqa: E402
from maker_execution import review as maker_review  # noqa: E402
from overnight_reversal import review as overnight_review  # noqa: E402
from options_vrp import review as options_review  # noqa: E402
from quality_factor import review as quality_review  # noqa: E402
from execution_reality import execution_costs  # noqa: E402
from global_markets import BY_SYMBOL, WorldMarkets  # noqa: E402
from leadlag import ALPHA, scan as leadlag_scan  # noqa: E402
from news_gate import review as news_review  # noqa: E402
from pairs_backtest import DEFAULT_BORROW_BPS, review as pairs_review  # noqa: E402
from pead import review as pead_review  # noqa: E402
from rotation_review import review as rotation_review  # noqa: E402
from rotation_risk import review as rotation_risk_review  # noqa: E402
from survivorship import REGISTRY_NAME, audit_series, load_registry  # noqa: E402
from tools.full_review import summarize  # noqa: E402
from tools.global_backtest import prepared_dataset  # noqa: E402


def _write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(path)
    return path


def run(data_dir, *, min_bars=900, write=True):
    """Run all local gates; return the summary plus per-gate errors."""
    data_dir = Path(data_dir)
    directory = data_dir / "backtests"
    calibration = apply_to_execution(data_dir)
    world = WorldMarkets(data_dir)
    data = prepared_dataset(world, min_bars=min_bars, execution=True)
    errors, gates = {}, {}

    def guarded(name, function):
        try:
            value = function()
            gates[name] = "ok"
            return value
        except Exception as exc:  # one broken gate must not hide the others
            errors[name] = f"{type(exc).__name__}: {str(exc)[:220]}"
            gates[name] = "error"
            return None

    rotation = guarded("rotation", lambda: rotation_review(data))
    if rotation:
        _write(directory / "rotation-review.json", rotation)
    risk = guarded("rotation_risk", lambda: rotation_risk_review(data, baseline=rotation))
    if risk:
        _write(directory / "rotation-risk.json", risk)
    pairs = guarded("pairs", lambda: pairs_review(data, borrow_bps=DEFAULT_BORROW_BPS))
    if pairs:
        _write(directory / "pairs-review.json", pairs)
    overnight = guarded("overnight", lambda: overnight_review(data, data_dir))
    if overnight:
        _write(directory / "overnight-reversal.json", overnight)
    options = guarded("options", lambda: options_review(data_dir, data))
    if options:
        _write(directory / "options-vrp.json", options)
    tone = guarded("earnings_tone", lambda: earnings_tone_review(data_dir, data, world))
    if tone:
        _write(directory / "earnings-tone.json", tone)
    quality = guarded("quality", lambda: quality_review(data, data_dir))
    if quality:
        _write(directory / "quality-factor.json", quality)
    carry = guarded("carry", lambda: carry_report(data_dir, world))
    if carry:
        _write(directory / "carry-review.json", carry)
    funding_carry = guarded("funding_carry",
                            lambda: funding_carry_review(data_dir, allow_fetch=False))
    if funding_carry:
        _write(directory / "funding-carry.json", funding_carry)
    funding_cross = guarded("funding_cross_section",
                            lambda: review_cross_section(data_dir, allow_fetch=False))
    if funding_cross:
        _write(directory / "funding-cross-section.json", funding_cross)
    maker = guarded("maker_execution",
                    lambda: maker_review(data_dir, FUNDING_SYMBOLS))
    if maker:
        _write(directory / "maker-execution.json", maker)
    carry_forward = guarded("carry_forward",
                            lambda: carry_forward_review(data_dir, allow_fetch=False))
    if carry_forward:
        _write(directory / "carry-forward.json", carry_forward)
    pead = guarded("pead", lambda: pead_review(
        data_dir, data, world,
        symbols=[symbol for symbol in data
                 if BY_SYMBOL.get(symbol) and BY_SYMBOL[symbol].category == "Aktien USA"]))
    if pead:
        _write(directory / "pead-review.json", pead)
    leadlag = guarded("leadlag", lambda: leadlag_scan(world, data, lags=(0, 1)))
    if leadlag:
        rows, correction = leadlag
        _write(directory / "leadlag-scan.json", {
            "mode": "PAPER_ONLY", "source": "Yahoo-Tagesdaten", "lags": [0, 1],
            "alpha": ALPHA, "tests": correction["tests"],
            "rejected": len(correction["rejected"]),
            "passed": [f"{row['symbol']}@{row['lag_sessions']}" for row in rows
                       if row["rule"]["passed"]],
            "rows": rows,
            "note": ("Regel: Vorzeichen des auf 60 % gefitteten Beta, Handel im "
                     "letzten 40-%-Fenster, Kosten je Positionswechsel. Kein Orderrecht."),
        })
    costs = {symbol: execution_costs(BY_SYMBOL.get(symbol), bars)
             for symbol, (bars, _rules) in data.items() if BY_SYMBOL.get(symbol)}
    news = guarded("news", lambda: news_review(data_dir, data, costs_by_symbol=costs))
    if news:
        _write(directory / "news-gate.json", news)
    universe = guarded("universe", lambda: {
        "mode": "PAPER_ONLY",
        **audit_series({symbol: bars for symbol, (bars, _rules) in data.items()},
                       load_registry(data_dir / "global" / REGISTRY_NAME)),
    })
    if universe:
        _write(directory / "universe-audit.json", universe)
    cost = guarded("cost", lambda: cost_report(data_dir))
    if cost:
        _write(directory / "cost-report.json", cost)

    summary = summarize(directory)
    summary["gates"]["research_gates"] = gates
    summary["gate_errors"] = errors
    summary["data"] = {"symbols": len(data), "min_bars": min_bars,
                       "calibration_active": bool(calibration.get("active"))}
    if write:
        _write(directory / "research-summary.json", summary)
    return {"status": "ok" if not errors else "partial", "gates": gates,
            "errors": errors, "summary": summary,
            "report": str(directory / "research-summary.json")}


def main():
    parser = argparse.ArgumentParser(description="Alle lokalen Research-Gates")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--min-bars", type=int, default=900)
    args = parser.parse_args()
    result = run(args.data_dir, min_bars=args.min_bars)
    summary = result["summary"]
    gates = summary.get("gates") or {}
    print(f"Status: {result['status']} · Daten {summary['data']['symbols']} Märkte · "
          f"Kalibrierung {summary['data']['calibration_active']}")
    for key in ("rotation_passes", "rotation_risk_passes", "benchmark_passes",
                "pairs_passed", "pead_survives", "overnight_status",
                "funding_carry_status", "funding_carry_candidates",
                "funding_cross_candidate", "maker_legs_within_5bp",
                "maker_realistic_candidates", "carry_forward_status",
                "carry_forward_closed", "carry_forward_abort",
                "options_status", "tone_status", "quality_status",
                "world_qualified"):
        print(f"  {key:<26}{gates.get(key)}")
    if result["errors"]:
        print("  Fehler: " + ", ".join(result["errors"]))
    print(f"Bericht: {result['report']}")


if __name__ == "__main__":
    main()
