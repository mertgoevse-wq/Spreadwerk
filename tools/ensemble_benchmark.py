"""Fair, cost-aware benchmark for the shared decision layer.

Input is a JSONL file with one decision window per line::

    {"decision_at": "2026-01-01T00:00:00+00:00",
     "outcome_at": "2026-01-02T00:00:00+00:00",
     "signals": {"lightgbm": {"direction": "up", "confidence": 0.61},
                 "lstm": {"direction": "up", "confidence": 0.7},
                 "ppo": {"direction": "abstain"},
                 "finbert": {"direction": "down", "confidence": 0.8}},
     "forward_return": 0.012,
     "risk_allowed": true}

Every policy sees the same windows and the same round-trip cost. Without stored
per-bar signals the report stays ``INSUFFICIENT_EVIDENCE`` instead of inventing
a comparison.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from paper_ensemble import BenchmarkSample, Direction, EnsembleConfig, Model, ModelSignal, benchmark  # noqa: E402


def _signal(model: str, row) -> ModelSignal:
    if isinstance(row, str):
        return ModelSignal(model, row)
    if not isinstance(row, dict):
        raise ValueError(f"Signal für {model} ist weder Text noch Objekt.")
    return ModelSignal(model, row.get("direction"), row.get("confidence"))


def load_samples(path: Path) -> list[BenchmarkSample]:
    samples = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            signals = tuple(_signal(model, value) for model, value in (row.get("signals") or {}).items())
            samples.append(BenchmarkSample(
                datetime.fromisoformat(row["decision_at"]),
                datetime.fromisoformat(row["outcome_at"]),
                signals,
                row["forward_return"],
                row["risk_allowed"],
            ))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Zeile {number}: {exc}") from exc
    return samples


def run(source: Path, *, roundtrip_cost_bps: float, output: Path | None = None,
        config: EnsembleConfig | None = None) -> dict:
    config = config or EnsembleConfig()
    if not source.is_file():
        payload = {
            "mode": "RESEARCH_ONLY",
            "status": "insufficient_evidence",
            "samples": 0,
            "reason": "Keine gespeicherten Pro-Bar-Signale vorhanden.",
            "evidence_gaps": ["no_samples"],
            "promotion_allowed": False,
            "next_step": "Signale pro Bar aus Walk-Forward exportieren und als JSONL übergeben.",
            "note": "Ein Backtest oder Replay ist kein ausgeführter Umlauf.",
        }
    else:
        result = benchmark(load_samples(source), roundtrip_cost_bps=roundtrip_cost_bps, config=config)
        payload = result.view()
        payload["source"] = str(source)
        payload["missing"] = {
            "drawdown_note": "Drawdown je Politik aus dem Equity-Pfad der Netto-Renditen.",
            "news_note": "FinBERT hat in dieser Schicht keine Stimme; mit/ohne Nachrichten ist "
                         "daher identisch, solange keine eigene vorab festgelegte Regel existiert.",
        }
    output = output or Path(ROOT) / "data" / "models" / "ensemble-benchmark.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fairer Benchmark der gemeinsamen Entscheidungsschicht.")
    parser.add_argument("--input", default="", help="JSONL mit Entscheidungsfenstern.")
    parser.add_argument("--output", default="data/models/ensemble-benchmark.json")
    parser.add_argument("--cost-bps", type=float, default=20.0,
                        help="Roundtrip-Kosten in Basispunkten (Gebühr + Spread + Slippage).")
    parser.add_argument("--min-samples", type=int, default=20)
    parser.add_argument("--min-trades", type=int, default=5)
    parser.add_argument("--min-model-observations", type=int, default=10)
    args = parser.parse_args(argv)
    config = EnsembleConfig(min_samples=max(args.min_samples, 1), min_trades=max(args.min_trades, 1),
                            min_model_observations=max(args.min_model_observations, 1))
    payload = run(Path(args.input) if args.input else Path("__missing__"), roundtrip_cost_bps=args.cost_bps,
                  output=Path(args.output), config=config)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
