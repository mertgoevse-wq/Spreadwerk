"""Bounded nightly retraining with a frozen reference and no auto-promotion.

Run by hand or from the Windows task scheduler:

    python tools/nightly_train.py --data-dir data --max-markets 5
    python tools/nightly_train.py --data-dir data --dry-run

The job only starts when the data changed, measurable drift was supplied, or no
reference exists. It trains a bounded model set, records data/config/model
versions and compares a candidate only if real metrics were supplied through
``--candidate-json``. Without measurements the verdict is ``inconclusive``.

It never swaps a model into order execution and never edits code or risk rules.
"""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / "tools"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import training_governance as gov  # noqa: E402
from train_all_models import train_all_models  # noqa: E402


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Begrenztes Nachtraining mit eingefrorener Referenz.")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--scope", default="core", choices=["core", "all_markets", "orderbook", "full_history"])
    parser.add_argument("--max-markets", type=int, default=5)
    parser.add_argument("--steps", default="lightgbm,lstm,ppo",
                        help="Begrenzte Schrittmenge, Standard: lightgbm,lstm,ppo.")
    parser.add_argument("--candidate-json", default="",
                        help="Gemessene Kandidatenmetriken: net_eur, max_drawdown_pct, trades.")
    parser.add_argument("--drift-pct", type=float, default=None)
    parser.add_argument("--drift-threshold-pct", type=float, default=15.0)
    parser.add_argument("--min-net-gain-eur", type=float, default=1.0)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir)
    due = {"due": True, "reason": "Erzwungen."} if args.force else gov.nightly_due(
        data_dir, drift_pct=args.drift_pct, drift_threshold_pct=args.drift_threshold_pct)
    if not due["due"] or args.dry_run:
        print(json.dumps({"status": "not_started" if not due["due"] else "dry_run", **due},
                         ensure_ascii=False, indent=2))
        return 0

    reference = _read_json(data_dir / "models" / "reference.json")
    if not reference:
        reference = gov.freeze_reference(data_dir, ROOT)

    steps = tuple(part.strip() for part in args.steps.split(",") if part.strip())
    summary = train_all_models(
        data_dir, scope=args.scope, max_markets=max(args.max_markets, 1), steps=steps,
        skip_finbert_if_exists=True,
    )
    candidate = _read_json(Path(args.candidate_json)) if args.candidate_json else {}
    decision = gov.compare_candidate(reference, candidate, min_net_gain_eur=args.min_net_gain_eur)
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "run_id": summary.get("run_id"),
        "training_status": summary.get("status"),
        "steps": summary.get("steps"),
        "decision": decision,
        "data": gov.data_version(data_dir),
        "model": gov.model_version(data_dir),
        "config": gov.config_version(ROOT),
        "note": "Kein automatischer Modellwechsel; Freigabe bleibt manuell. PAPER_ONLY.",
    }
    target = data_dir / "models" / "nightly"
    target.mkdir(parents=True, exist_ok=True)
    (target / f"{payload['run_id'] or 'run'}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    gov.record_nightly(data_dir, {"decision": decision, "run_id": payload["run_id"]})
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
