"""Four-role paper-only model council with a local JSONL bus.

Roles map onto existing free/auto router tasks. A role can only return one of
the review verdicts; it never receives exchange credentials and has no order
method. The council records messages even when a provider fails and only
reports a consensus, never an executable instruction.
"""
from __future__ import annotations

import json
from pathlib import Path
from time import time

ROLES = {
    "research": ("research_analyst", "Prüft Datenqualität, Marktbreite und Strategiehypothesen."),
    "risk": ("diagnostics", "Prüft Drawdown, Kill-Linien, Korrelation und Liquiditätsgrenzen."),
    "trainer": ("ml_trainer", "Prüft Labels, Leakage, Modellgüte und Trainingsaufwand."),
    "critic": ("fast_analysis", "Sucht Gegenargumente und benennt die schwächste Annahme."),
}
VERDICTS = {"KEEP_PAPER", "TUNE_FEATURES", "LOWER_RISK", "STOP_STRATEGY"}
MAX_MESSAGES = 400


class Council:
    def __init__(self, router, bus_path):
        self.router = router
        self.bus_path = Path(bus_path)

    def _ask(self, role, task, payload):
        prompt = (
            f"Rolle: {role}. {ROLES[role][1]} "
            "Spreadwerk ist PAPER_ONLY: keine echten Orders, keine Auszahlungen, "
            "keine Hebel und keine Gate-Änderung. Bewerte den Zyklus und antworte "
            "als JSON mit verdict, summary (max. 300 Zeichen) und next_experiment. "
            "Erlaubte Verdikte: KEEP_PAPER, TUNE_FEATURES, LOWER_RISK, STOP_STRATEGY. Daten:\n"
            + json.dumps(payload, ensure_ascii=False)[:9000]
        )
        if task == "research_analyst":
            result = self.router.review(payload, timeout=30)
        else:
            result = self.router.review(payload, task=task, timeout=30)
        data = result.get("data") or {}
        verdict = data.get("verdict")
        if verdict not in VERDICTS:
            raise ValueError(f"Unzulässiges Verdikt: {verdict!r}")
        return {
            "role": role, "task": task, "verdict": verdict,
            "summary": str(data.get("summary") or "")[:300],
            "next_experiment": str(data.get("next_experiment") or "")[:300],
            "provider": result.get("provider"), "model": result.get("model"),
            "cached": bool(result.get("cached")), "ok": True,
        }

    def deliberate(self, payload):
        messages = []
        for role, (task, _) in ROLES.items():
            try:
                messages.append(self._ask(role, task, payload))
            except Exception as exc:  # provider failure must not stop the council
                messages.append({"role": role, "task": task, "ok": False,
                                 "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
        valid = [message for message in messages if message.get("ok")]
        counts = {verdict: 0 for verdict in VERDICTS}
        for message in valid:
            counts[message["verdict"]] += 1
        winner = max(VERDICTS, key=lambda verdict: (counts[verdict], verdict == "KEEP_PAPER"))
        consensus = counts[winner] >= 2
        round_ = {
            "ts": time(), "paper_only": True, "order_permission": False,
            "roles": list(ROLES), "messages": messages, "votes": counts,
            "consensus": winner if consensus else None,
            "confidence": round(counts[winner] / len(valid), 4) if valid else 0.0,
            "note": "Beratung ohne Orderrecht; der Autopilot bleibt allein ausführend.",
        }
        self._append(round_)
        return round_

    def _append(self, round_):
        self.bus_path.parent.mkdir(parents=True, exist_ok=True)
        with self.bus_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(round_, ensure_ascii=False) + "\n")
        try:
            lines = self.bus_path.read_text(encoding="utf-8").splitlines()
            if len(lines) > MAX_MESSAGES:
                self.bus_path.write_text("\n".join(lines[-MAX_MESSAGES:]) + "\n", encoding="utf-8")
        except OSError:
            pass

    def snapshot(self):
        try:
            lines = self.bus_path.read_text(encoding="utf-8").splitlines()
            return json.loads(lines[-1]) if lines else None
        except (OSError, ValueError):
            return None
