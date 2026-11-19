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
    def _swarm_symbol(raw):
        if not isinstance(raw, str):
            return ""
        text = raw.strip()
        if ":" in text:
            text = text.split(":", 1)[1].strip()
        return text

    def evaluate_swarm_run(self, swarm_snapshot):
        """Promote verified 25 EUR swarm holdout winners and log top rejections."""
        if not isinstance(swarm_snapshot, dict):
            raise ValueError("Kein Schwarm-Bericht.")
        state = self._load()
        markets = dict(state.get("markets") or {})
        status = swarm_snapshot.get("status")
        if status is not None and status not in {"COMPLETE", "PARTIAL"}:
            return {"promotions": [], "rejections": [],
                    "champions": len(markets), "best": self.best(state)}

        candidates_by_market = {}
        for entry in swarm_snapshot.get("markets") or ():
            if not isinstance(entry, dict):
                continue
            best = entry.get("best_holdout")
            if not isinstance(best, dict):
                continue
            raw_market = entry.get("market") or entry.get("symbol")
            if not isinstance(raw_market, str) or not raw_market.strip():
                continue
            candidates_by_market[raw_market] = {
                **best,
                "market": raw_market,
                "data_until": entry.get("data_until") or swarm_snapshot.get("observed_until"),
            }
        for entry in swarm_snapshot.get("top_candidates") or ():
            if not isinstance(entry, dict):
                continue
            raw_market = entry.get("market") or entry.get("symbol")
            if not isinstance(raw_market, str) or not raw_market.strip():
                continue
            if raw_market not in candidates_by_market and entry.get("ending_eur") is not None:
                candidates_by_market[raw_market] = {
                    **entry,
                    "market": raw_market,
                    "data_until": entry.get("data_until") or swarm_snapshot.get("observed_until"),
                }

        ordered = sorted(
            candidates_by_market.values(),
            key=lambda item: (
                bool(item.get("passed_at_25") is True),
                float(item.get("ending_eur") or 0.0),
                float(item.get("stress_ending_eur") or 0.0),
            ),
            reverse=True,
        )

        promotions, rejections = [], []
        for item in ordered:
            raw_market = item["market"]
            symbol = self._swarm_symbol(raw_market)
            if not symbol:
                continue
            try:
                ending_eur = float(item.get("ending_eur"))
                realized_net = float(item.get("realized_net_pnl_eur"))
            except (TypeError, ValueError):
                continue
            raw_stress = item.get("stress_ending_eur")
            try:
                stress_ending = float(raw_stress) if raw_stress is not None else None
            except (TypeError, ValueError):
                stress_ending = None

            passed_at_25 = item.get("passed_at_25") is True
            verified = (
                passed_at_25
                and ending_eur > 25.0
                and realized_net > 0.0
                and stress_ending is not None
                and stress_ending > 25.0
            )
            score = round(ending_eur, 4)
            candidate = {
                "symbol": symbol,
                "market": raw_market,
                "score_eur": score,
                "ending_eur": score,
                "realized_net_pnl_eur": round(realized_net, 4),
                "stress_ending_eur": round(stress_ending, 4) if stress_ending is not None else None,
                "over_passive_eur": item.get("over_passive_eur"),
                "over_trend_eur": item.get("over_trend_eur"),
                "round_trips": item.get("round_trips"),
                "max_drawdown_pct": item.get("max_drawdown_pct"),
                "family": item.get("family"),
                "parameters": item.get("parameters"),
                "passed_at_25": passed_at_25,
                "qualified": verified,
                "source": "strategy_swarm",
                "run_id": swarm_snapshot.get("id"),
                "data_until": item.get("data_until"),
            }
            current = markets.get(symbol)
            if verified and (current is None or score > float(current.get("score_eur", 0)) + 0.01):
                markets[symbol] = {**candidate, "updated_at": time()}
                promotions.append(candidate)
            else:
                if not passed_at_25:
                    reason = "nicht bei 25 € bestanden"
                elif ending_eur <= 25.0:
                    reason = "Endwert nicht über 25 €"
                elif realized_net <= 0.0:
                    reason = "kein realisierter Gewinn"
                elif stress_ending is None or stress_ending <= 25.0:
                    reason = "Stress-Test nicht über 25 €"
                else:
                    reason = "nicht besser als Champion"
                rejections.append({**candidate, "reason": reason})

        saved_promotions = (
            (list(state.get("promotions") or []) + promotions)[-20:]
            if promotions else list(state.get("promotions") or [])[-20:]
        )
        saved_rejections = rejections[:40] if rejections else list(state.get("rejections") or [])[-40:]
        payload = {
            "version": 1,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "source_report_ts": state.get("source_report_ts"),
            "source_swarm_run_id": swarm_snapshot.get("id"),
            "markets": markets,
            "promotions": saved_promotions,
            "rejections": saved_rejections,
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
        markets = payload.get("markets") or {}
        result = {
            "champions": len(markets),
            "markets": markets,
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
