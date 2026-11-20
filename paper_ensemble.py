"""Shared decision layer and cost-aware benchmark for the research models.

LightGBM, LSTM, PPO and FinBERT are merged into one signal format. The technical
models (LightGBM, LSTM, PPO) carry the vote; FinBERT can veto nothing and can
create nothing on its own. Risk, data staleness and missing signals are checked
before a long signal becomes actionable.

This module is research only. ``promotion_allowed`` is always ``False``: a
backtest or replay is not an executed fill and never unlocks order execution.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import math
from typing import Iterable, Sequence


class Model(str, Enum):
    LIGHTGBM = "lightgbm"
    LSTM = "lstm"
    PPO = "ppo"
    FINBERT = "finbert"


class Direction(str, Enum):
    UP = "up"
    DOWN = "down"
    ABSTAIN = "abstain"
    UNAVAILABLE = "unavailable"


class Action(str, Enum):
    LONG = "long"
    CASH = "cash"


class DecisionReason(str, Enum):
    UP_CONSENSUS = "up_consensus"
    DOWN_CONSENSUS = "down_consensus"
    TECHNICAL_CONFLICT = "technical_conflict"
    INSUFFICIENT_CONSENSUS = "insufficient_consensus"
    RISK_BLOCKED = "risk_blocked"


class BenchmarkStatus(str, Enum):
    BEATS_BASELINES = "beats_baselines"
    NOT_BETTER_THAN_BASELINES = "not_better_than_baselines"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


TECHNICAL_MODELS = (Model.LIGHTGBM, Model.LSTM, Model.PPO)


def _finite(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


@dataclass(frozen=True)
class ModelSignal:
    """One model's direction for one decision time."""

    model: Model
    direction: Direction
    confidence: float | None = None

    def __post_init__(self) -> None:
        try:
            model = Model(self.model)
            direction = Direction(self.direction)
        except ValueError as exc:
            raise ValueError(f"Unbekanntes Modell oder Richtung: {exc}") from exc
        object.__setattr__(self, "model", model)
        object.__setattr__(self, "direction", direction)
        if direction in (Direction.ABSTAIN, Direction.UNAVAILABLE):
            if self.confidence is not None:
                raise ValueError("Enthaltung und fehlendes Signal tragen keine Konfidenz.")
            return
        if not _finite(self.confidence) or not 0 <= float(self.confidence) <= 1:
            raise ValueError("Richtungssignal braucht eine Konfidenz zwischen 0 und 1.")
        object.__setattr__(self, "confidence", float(self.confidence))


@dataclass(frozen=True)
class EnsembleConfig:
    min_agreeing_models: int = 2
    conflict_confidence: float = 0.7
    min_samples: int = 20
    min_trades: int = 5
    min_model_observations: int = 10

    def __post_init__(self) -> None:
        for name in ("min_agreeing_models", "min_samples", "min_trades", "min_model_observations"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} muss eine positive ganze Zahl sein.")
        if self.min_agreeing_models < 2:
            raise ValueError("Mindestens zwei technische Modelle müssen zustimmen.")
        if not _finite(self.conflict_confidence) or not 0 < float(self.conflict_confidence) <= 1:
            raise ValueError("Konfliktschwelle muss zwischen 0 und 1 liegen.")
        object.__setattr__(self, "conflict_confidence", float(self.conflict_confidence))


@dataclass(frozen=True)
class EnsembleDecision:
    action: Action
    reason: DecisionReason
    signals: tuple[ModelSignal, ...]

    @property
    def finbert(self) -> ModelSignal:
        return next(signal for signal in self.signals if signal.model is Model.FINBERT)


def _normalise(signals: Sequence[ModelSignal]) -> tuple[ModelSignal, ...]:
    given: dict[Model, ModelSignal] = {}
    for signal in signals:
        if not isinstance(signal, ModelSignal):
            raise ValueError("Nur ModelSignal-Objekte sind erlaubt.")
        if signal.model in given:
            raise ValueError(f"Modell {signal.model.value} kommt mehrfach vor.")
        given[signal.model] = signal
    return tuple(given.get(model) or ModelSignal(model, Direction.UNAVAILABLE)
                 for model in Model)


def decide(signals: Iterable[ModelSignal], *, risk_allowed: bool,
           config: EnsembleConfig | None = None) -> EnsembleDecision:
    """Merge the model signals into one long-or-cash decision.

    Conflicting confident technical models, missing consensus and a closed risk
    gate all end in cash. A down consensus means cash, never a short.
    """
    if not isinstance(risk_allowed, bool):
        raise ValueError("risk_allowed muss ein Wahrheitswert sein.")
    config = config or EnsembleConfig()
    ordered = _normalise(tuple(signals))
    if not risk_allowed:
        return EnsembleDecision(Action.CASH, DecisionReason.RISK_BLOCKED, ordered)
    technical = [signal for signal in ordered if signal.model in TECHNICAL_MODELS]
    up = [signal for signal in technical if signal.direction is Direction.UP]
    down = [signal for signal in technical if signal.direction is Direction.DOWN]
    agreement = config.min_agreeing_models

    if len(up) >= agreement and len(up) > len(down):
        if any(signal.confidence >= config.conflict_confidence for signal in down):
            return EnsembleDecision(Action.CASH, DecisionReason.TECHNICAL_CONFLICT, ordered)
        return EnsembleDecision(Action.LONG, DecisionReason.UP_CONSENSUS, ordered)
    if len(down) >= agreement and len(down) > len(up):
        if any(signal.confidence >= config.conflict_confidence for signal in up):
            return EnsembleDecision(Action.CASH, DecisionReason.TECHNICAL_CONFLICT, ordered)
        return EnsembleDecision(Action.CASH, DecisionReason.DOWN_CONSENSUS, ordered)
    if up and down:
        return EnsembleDecision(Action.CASH, DecisionReason.TECHNICAL_CONFLICT, ordered)
    return EnsembleDecision(Action.CASH, DecisionReason.INSUFFICIENT_CONSENSUS, ordered)


@dataclass(frozen=True)
class BenchmarkSample:
    decision_at: datetime
    outcome_at: datetime
    signals: tuple[ModelSignal, ...]
    forward_return: float
    risk_allowed: bool

    def __post_init__(self) -> None:
        for name, stamp in (("decision_at", self.decision_at), ("outcome_at", self.outcome_at)):
            if not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp.utcoffset() is None:
                raise ValueError(f"{name} braucht eine zeitzonenbewusste UTC-Zeit.")
        if self.outcome_at <= self.decision_at:
            raise ValueError("Das Ergebnis muss nach der Entscheidung liegen.")
        if not _finite(self.forward_return) or not -1 < float(self.forward_return) < math.inf:
            raise ValueError("Forward-Return muss endlich und größer als -1 sein.")
        if not isinstance(self.risk_allowed, bool):
            raise ValueError("risk_allowed muss ein Wahrheitswert sein.")
        object.__setattr__(self, "signals", tuple(ModelSignal(*row) if not isinstance(row, ModelSignal) else row
                                                 for row in self.signals))
        object.__setattr__(self, "forward_return", float(self.forward_return))


@dataclass
class Performance:
    """Net result of one policy on the identical sample and cost assumptions."""

    sample_count: int = 0
    trade_count: int = 0
    usable_observations: int = 0
    net_return_sum: float = 0.0
    equity_path: list[float] = field(default_factory=list)
    max_drawdown_pct: float = 0.0

    def __post_init__(self) -> None:
        self.equity_path = [1.0]
        self.max_drawdown_pct = 0.0

    def record_trade(self, forward_return: float, cost: float) -> None:
        net = forward_return - cost
        self.trade_count += 1
        self.net_return_sum += net
        equity = self.equity_path[-1] * (1 + net)
        self.equity_path.append(equity)
        peak = max(self.equity_path)
        if peak > 0:
            self.max_drawdown_pct = max(self.max_drawdown_pct, (peak - equity) / peak * 100.0)

    def view(self) -> dict:
        return {
            "sample_count": self.sample_count,
            "trade_count": self.trade_count,
            "usable_observations": self.usable_observations,
            "net_return_sum": round(self.net_return_sum, 8),
            "max_drawdown_pct": round(self.max_drawdown_pct, 4),
        }


@dataclass
class BenchmarkResult:
    status: BenchmarkStatus
    cost_bps: float
    samples: int
    ensemble: Performance
    cash: Performance
    per_model: dict[Model, Performance]
    evidence_gaps: tuple[str, ...]
    promotion_allowed: bool = False

    def view(self) -> dict:
        return {
            "mode": "RESEARCH_ONLY",
            "promotion_allowed": False,
            "status": self.status.value,
            "cost_bps": self.cost_bps,
            "samples": self.samples,
            "ensemble": self.ensemble.view(),
            "cash": self.cash.view(),
            "per_model": {model.value: row.view() for model, row in self.per_model.items()},
            "evidence_gaps": list(self.evidence_gaps),
            "note": "Replay/Backtest mit Kosten; kein ausgeführter Umlauf.",
        }


def benchmark(samples: Iterable[BenchmarkSample], *, roundtrip_cost_bps: float,
              config: EnsembleConfig | None = None) -> BenchmarkResult:
    """Compare ensemble, each single model and cash on the same chronological sample."""
    if not _finite(roundtrip_cost_bps) or float(roundtrip_cost_bps) < 0:
        raise ValueError("Kosten müssen nicht-negativ und endlich sein.")
    config = config or EnsembleConfig()
    cost = float(roundtrip_cost_bps) / 10_000
    ensemble = Performance()
    cash = Performance()
    per_model = {model: Performance() for model in Model}
    previous: BenchmarkSample | None = None
    count = 0

    for sample in samples:
        if not isinstance(sample, BenchmarkSample):
            raise ValueError("Nur BenchmarkSample-Objekte sind erlaubt.")
        if previous is not None and sample.decision_at < previous.outcome_at:
            # Contiguous windows are fine; overlaps and duplicates are not.
            raise ValueError("Stichproben müssen chronologisch und überlappungsfrei sein.")
        previous = sample
        count += 1
        ordered = _normalise(sample.signals)
        cash.sample_count += 1
        cash.usable_observations += 1

        decision = decide(ordered, risk_allowed=sample.risk_allowed, config=config)
        intent = decide(ordered, risk_allowed=True, config=config)
        ensemble.sample_count += 1
        if intent.reason is DecisionReason.UP_CONSENSUS:
            # Usable covers the long intent, including a risk veto on that intent.
            ensemble.usable_observations += 1
            if decision.action is Action.LONG:
                ensemble.record_trade(sample.forward_return, cost)

        for signal in ordered:
            row = per_model[signal.model]
            row.sample_count += 1
            if signal.direction is Direction.UNAVAILABLE:
                continue
            if signal.direction is Direction.UP and sample.risk_allowed:
                row.usable_observations += 1
                row.record_trade(sample.forward_return, cost)
            elif signal.direction is Direction.DOWN and sample.risk_allowed:
                row.usable_observations += 1

    gaps: list[str] = []
    if ensemble.sample_count < config.min_samples:
        gaps.append("min_samples")
    if ensemble.trade_count < config.min_trades:
        gaps.append("min_trades")
    for model in Model:
        if per_model[model].usable_observations < config.min_model_observations:
            gaps.append(f"model:{model.value}")

    if gaps:
        status = BenchmarkStatus.INSUFFICIENT_EVIDENCE
    else:
        baselines = [cash.net_return_sum, *(row.net_return_sum for row in per_model.values())]
        better = ensemble.net_return_sum > max(baselines)
        status = (BenchmarkStatus.BEATS_BASELINES if better
                  else BenchmarkStatus.NOT_BETTER_THAN_BASELINES)
    return BenchmarkResult(
        status=status,
        cost_bps=float(roundtrip_cost_bps),
        samples=count,
        ensemble=ensemble,
        cash=cash,
        per_model=per_model,
        evidence_gaps=tuple(gaps),
        # Never unlock order execution from a research result.
        promotion_allowed=False,
    )
