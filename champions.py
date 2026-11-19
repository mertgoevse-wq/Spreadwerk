"""Champion-challenger store for walk-forward strategy reports.

A challenger replaces a champion only when it is qualified and its median
out-of-sample ending equity is strictly better. Negative results are kept as
rejected challengers instead of being silently discarded.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import median
from time import time


def _ending(fold):
    for item in fold.get("results") or ():
        if item.get("case") == "base":
            return item.get("strategy") or {}
    return {}


class ChampionStore:
    def __init__(self, models_dir: Path):
        self.path = Path(models_dir) / "champions.json"
        self.models_dir = Path(models_dir)

    def _load(self):
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, payload):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        pending = self.path.with_suffix(".tmp")
        pending.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(self.path)

    def evaluate_report(self, report, *, source="walk_forward"):
        if not isinstance(report, dict):
            raise ValueError("Kein Trainingsbericht.")
        state = self._load()
        markets = dict(state.get("markets") or {})
        promotions, rejections = [], []
        for market in report.get("markets") or ():
            if not isinstance(market, dict):
                continue
            symbol = market.get("symbol")
            folds = [fold for fold in (market.get("folds") or ()) if isinstance(fold, dict)]
            if not isinstance(symbol, str) or not folds:
                continue
            endings = [float(_ending(fold).get("ending_eur")) for fold in folds
                       if _ending(fold).get("ending_eur") is not None]
            if not endings:
                continue
            score = round(median(endings), 4)
            qualified = bool(market.get("qualified")) and score > float(report.get("initial_eur", 25))
            candidate = {
                "symbol": symbol,
                "score_eur": score,
                "fold_endings": [round(value, 4) for value in endings],
                "qualified": qualified,
                "source": source,
                "report_ts": report.get("ts"),
                "data_until": report.get("data_until"),
                "cleanup_verified": bool((report.get("cleanup") or {}).get("verified")),
            }
            current = markets.get(symbol)
            if qualified and (current is None or score > float(current.get("score_eur", 0)) + 0.01):
                markets[symbol] = {**candidate, "updated_at": time()}
                promotions.append(candidate)
            else:
                reason = "nicht qualifiziert" if not qualified else "nicht besser als Champion"
                rejections.append({**candidate, "reason": reason})
        payload = {
            "version": 1,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "source_report_ts": report.get("ts"),
            "markets": markets,
            "promotions": promotions[-20:],
            "rejections": rejections[-40:],
        }
        self._save(payload)
        return {"promotions": promotions, "rejections": rejections,
                "champions": len(markets), "best": self.best(payload)}

    @staticmethod
    def best(payload=None):
        markets = (payload or {}).get("markets") or {}
        if not markets:
            return None
        symbol, item = max(markets.items(), key=lambda pair: float(pair[1].get("score_eur", 0)))
        return {"symbol": symbol, **item}

    def summary(self, live=None):
        payload = self._load()
        result = {
            "champions": len(payload.get("markets") or {}),
            "best": self.best(payload),
            "last_promotions": payload.get("promotions") or [],
            "last_rejections": payload.get("rejections") or [],
            "updated_at": payload.get("updated_at"),
        }
        if live is not None:
            result["not_discriminative"] = self.discrimination(live)
        return result

    @staticmethod
    def discrimination(live=None):
        live = live or {}
        validation = live.get("validation") or {}
        unique = validation.get("unique_labels")
        status = live.get("status")
        counts = validation.get("label_counts") or {}
        degenerate = status == "hold_only" or unique == 1 or (
            counts and max(counts.values()) / max(1, sum(counts.values())) > 0.95)
        return {
            "discriminative": not degenerate,
            "status": "NOT_DISCRIMINATIVE" if degenerate else "CANDIDATE",
            "reason": ("Nur eine Zielklasse; Modell sagt konstant HOLD."
                       if degenerate else "Mehrere Zielklassen beobachtet."),
            "unique_labels": unique,
            "label_counts": counts,
        }
