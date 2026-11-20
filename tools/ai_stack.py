"""Inspect and probe Spreadwerk's local AI stack.

  python tools/ai_stack.py --status
  python tools/ai_stack.py --probe          # real local plan + OpenClaw bridge call
  python tools/ai_stack.py --council        # real council round over configured providers

The council report never contains an executable instruction and no tool here can
place an order.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import local_ai  # noqa: E402
import openclaw_runtime  # noqa: E402

DATA = ROOT / "data"
SAMPLE = {
    "cycle": {"scope": "everything", "state": "RUNNING", "progress": 18.2},
    "account": {"equity_eur": 998.99, "trade_count": 0, "mode": "PAPER_ONLY"},
    "risk": {"kill_line_pct": 6.0, "correlation_limit": 0.6},
    "research": {"qualified": 0, "markets": 350},
}


def status():
    models = []
    if local_ai.ensure_running(wait_seconds=10):
        try:
            models = local_ai.models()
        except local_ai.LocalAIError:
            models = []
    return {
        "ollama": {"running": local_ai.running(), "version": None, "models": models,
                   "loaded": local_ai.loaded() if models else []},
        "recommendation": local_ai.recommend_model(16),
        "openclaw": openclaw_runtime.status(),
        "paper_only": True,
    }


def probe():
    coordinator = local_ai.LocalCoordinator()
    report = {"paper_only": True, "order_permission": False}
    try:
        report["local_plan"] = coordinator.plan(SAMPLE)
    except Exception as exc:  # noqa: BLE001 - report, do not hide
        report["local_plan_error"] = f"{type(exc).__name__}: {exc}"[:300]
    try:
        report["openclaw"] = openclaw_runtime.bridge_chat(
            "Antworte in einem Satz: Welche Aufgabe hat die Risiko-Rolle in einem Spielgeld-Trading-Labor?"
        )
    except Exception as exc:  # noqa: BLE001
        report["openclaw_error"] = f"{type(exc).__name__}: {exc}"[:300]
    return report


def council():
    from bot_network import Council
    from provider_registry import ProviderRegistry
    from router import TaskRouter

    registry = ProviderRegistry(DATA)
    router = TaskRouter(DATA, registry)
    round_ = Council(router, DATA / "agent_network.jsonl", local_ai.LocalCoordinator()).probe(SAMPLE)
    round_["configured_roles"] = registry.snapshot().get("roles")
    return round_


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--council", action="store_true")
    args = parser.parse_args()
    if not any((args.status, args.probe, args.council)):
        parser.error("Wähle --status, --probe oder --council.")
    result = {}
    if args.status:
        result["status"] = status()
    if args.probe:
        result["probe"] = probe()
    if args.council:
        result["council"] = council()
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
