"""Bounded, chronological research for one market's long-only paper strategies."""
from dataclasses import asdict, dataclass, replace
from bisect import bisect_left
from decimal import Decimal
from heapq import heappush, heappushpop
from itertools import islice
from math import isfinite, prod

from model_features import BUY, HOLD, SELL
from model_portfolio import Portfolio, Risk
from strategy_lab import fixed_trend


CAPITALS = (25, 100, 1_000, 25_000)
MIN_BARS = 160
MIN_HOLDOUT_BARS = 32
WARMUP = 80
SCREEN_BATCH = 256

# Each grid axis has an independent effect on the corresponding decision rule.
GRIDS = {
    "momentum": {
        "slow_window": range(25, 65), "fast_window": range(2, 25),
        "entry_bps": range(0, 241, 5), "exit_bps": range(0, 241, 5),
    },
    "mean_reversion": {
        "window": range(6, 65), "entry_z_hundredths": range(55, 301, 5),
        "exit_z_hundredths": range(-25, 151, 5),
    },
    "breakout": {
        "entry_window": range(12, 64), "exit_window": range(3, 12),
        "entry_bps": range(0, 156, 5), "exit_bps": range(0, 156, 5),
    },
    "spot_grid": {
        "anchor_window": range(9, 65), "atr_window": range(5, 33),
        "atr_multiplier_hundredths": range(100, 351, 25),
        "grid_intervals": range(4, 17, 2), "spacing": range(2),
    },
    "atr_trend": {
        "trend_window": range(20, 65), "entry_window": range(5, 30),
        "atr_window": range(8, 29, 2), "trail_mult_hundredths": range(150, 451, 25),
        "max_vol_bps": range(300, 1501, 100),
    },
}
SKIPPED_FAMILIES = {
    "imbalance": "Kein durchgehender Orderbuchpfad in der Kerzenprüfung.",
    "spread_regime": "Kein durchgehender historischer Spreadpfad in der Kerzenprüfung.",
    "pair_zscore": "Benötigt zwei ausgerichtete Zeitreihen.",
    "triangular": "Benötigt drei zeitgleiche Quotes und eine separate Umlaufsimulation.",
}


@dataclass(frozen=True)
class Candidate:
    key: str
    family: str
    values: tuple

    def describe(self):
        parameters = dict(zip(GRIDS[self.family], self.values))
        if self.family == "spot_grid":
            parameters["spacing"] = ("arithmetic", "geometric")[parameters["spacing"]]
        return {"key": self.key, "family": self.family, "parameters": parameters}


def candidate_registry(candidate_count=100_001):
    """Interleave families and permute their grids without sampling duplicates."""
    grids = [(family, tuple(parameters.values())) for family, parameters in GRIDS.items()]
    sizes = [prod(map(len, axes)) for _, axes in grids]
    if not isinstance(candidate_count, int) or not 1 <= candidate_count <= min(sizes) * len(grids):
        raise ValueError("Ungültige Anzahl für das eindeutige Kandidatenraster.")
    for index in range(candidate_count):
        sequence, family_index = divmod(index, len(grids))
        family, axes = grids[family_index]
        # The prime stride is coprime to every axis length in these grids.
        config_index = (104_729 + 65_537 * sequence) % sizes[family_index]
        value_index = config_index
        values = []
        for axis in axes:
            value_index, offset = divmod(value_index, len(axis))
            values.append(axis[offset])
        yield Candidate(f"{family}-{config_index:07d}", family, tuple(values))


class _Features:
    """Trailing indicators for a single split and its causal warmup."""

    def __init__(self, np, bars, start, stop):
        self.np = np
        left = start - WARMUP
        segment = bars[left:stop]
        self.opens = np.array([bar.open for bar in segment], dtype=np.float64)
        self.closes = np.array([bar.close for bar in segment], dtype=np.float64)
        self.highs = np.array([bar.high for bar in segment], dtype=np.float64)
        self.lows = np.array([bar.low for bar in segment], dtype=np.float64)
        # Signal at the previous completed close, fill at the next observed open.
        self.signal_rows = slice(WARMUP - 1, -1)
        self._cache = {}
        previous_close = np.concatenate((self.closes[:1], self.closes[:-1]))
        self.true_ranges = np.maximum(self.highs, previous_close) - np.minimum(self.lows, previous_close)

    def _cached(self, calculate, window):
        key = calculate.__func__, window
        if key not in self._cache:
            self._cache[key] = calculate(window)
        return self._cache[key]

    def _rolling(self, values, window):
        return self.np.lib.stride_tricks.sliding_window_view(values, window)

    def _mean(self, window):
        return self._rolling(self.closes, window).mean(axis=1)[WARMUP - window:-1]

    def _zscore(self, window):
        windows = self._rolling(self.closes, window)[WARMUP - window:-1]
        # Center at the current close in each window for stability on flat series.
        differences = windows - self.closes[self.signal_rows, None]
        deviation = differences.std(axis=1)
        return self.np.divide(-differences.mean(axis=1), deviation,
                              out=self.np.zeros_like(deviation), where=deviation > 0)

    def _prior_high(self, window):
        return self._rolling(self.highs, window).max(axis=1)[WARMUP - window - 1:-2]

    def _prior_low(self, window):
        return self._rolling(self.lows, window).min(axis=1)[WARMUP - window - 1:-2]

    def _atr(self, window):
        return self._rolling(self.true_ranges, window).mean(axis=1)[WARMUP - window:-1]

    def _grid_events(self, values, cost_floor):
        np = self.np
        anchor_window, atr_window, multiplier, intervals, spacing = values
        anchor = np.stack([self._cached(self._mean, v) for v in anchor_window])
        atr = np.stack([self._cached(self._atr, v) for v in atr_window])
        half_range = np.minimum(atr * multiplier[:, None] / 100, anchor * 0.75)
        bottom, top = anchor - half_range, anchor + half_range
        weights = 0.5 - 1 / intervals[:, None]
        spacing_ratio = top / bottom
        geometric = spacing[:, None] == 1
        buy_level = np.where(geometric, bottom * spacing_ratio ** weights,
                             bottom + 2 * half_range * weights)
        sell_level = np.where(geometric, bottom * spacing_ratio ** 0.5, anchor)
        close = self.closes[self.signal_rows]
        armed = sell_level > buy_level * cost_floor
        return armed & (close >= bottom) & (close <= buy_level), close >= sell_level

    def _atr_trailing_events(self, closes, atr, atr_w, trail_mult, buy_cond):
        """Convert vectorized entry triggers into causal ATR trailing-stop round trips."""
        np = self.np
        batch_size, length = buy_cond.shape
        buy = np.zeros((batch_size, length), dtype=bool)
        sell = np.zeros((batch_size, length), dtype=bool)
        bs, ts = np.nonzero(buy_cond)
        if not bs.size:
            return buy, sell
        counts = np.bincount(bs, minlength=batch_size).tolist()
        ts_list = ts.tolist()
        atr_ws = atr_w.tolist()
        trail_mults = trail_mult.tolist()
        offset = 0
        for b in range(batch_size):
            cnt = counts[b]
            if not cnt:
                continue
            idx = ts_list[offset:offset + cnt]
            offset += cnt
            key = ("_atr_next_exit", atr_ws[b], trail_mults[b])
            cached = self._cache.get(key)
            if cached is None:
                ne = [-1] * length
                thresh = (trail_mults[b] / 100.0) * atr[b]
                cached = (ne, thresh)
                self._cache[key] = cached
            else:
                ne, thresh = cached
            pos = 0
            while pos < cnt:
                entry = idx[pos]
                buy[b, entry] = True
                ex = ne[entry]
                if ex < 0:
                    if entry >= length - 1:
                        ex = length
                    else:
                        peaks = np.maximum.accumulate(closes[entry:])
                        hits = np.flatnonzero(closes[entry:] < peaks - thresh[entry:])
                        ex = entry + int(hits[0]) if hits.size else length
                    ne[entry] = ex
                if ex >= length:
                    break
                sell[b, ex] = True
                pos += 1
                while pos < cnt and idx[pos] <= ex:
                    pos += 1
        return buy, sell

    def events(self, family, candidates, grid_cost_floor=1.0):
        np = self.np
        values = np.array([candidate.values for candidate in candidates]).T
        if family == "momentum":
            slow, fast, entry, exit_ = values
            fast_mean = np.stack([self._cached(self._mean, v) for v in fast])
            slow_mean = np.stack([self._cached(self._mean, v) for v in slow])
            indicator = fast_mean / slow_mean - 1
            return indicator > entry[:, None] / 10_000, indicator < -exit_[:, None] / 10_000
        if family == "mean_reversion":
            windows, entry, exit_ = values
            indicator = np.stack([self._cached(self._zscore, v) for v in windows])
            return indicator <= -entry[:, None] / 100, indicator >= exit_[:, None] / 100
        if family == "spot_grid":
            return self._grid_events(values, grid_cost_floor)
        if family == "atr_trend":
            trend_w, entry_w, atr_w, trail_mult, max_vol = values
            closes = self.closes[self.signal_rows]
            trend = np.stack([self._cached(self._mean, int(v)) for v in trend_w])
            entry_high = np.stack([self._cached(self._prior_high, int(v)) for v in entry_w])
            atr = np.stack([self._cached(self._atr, int(v)) for v in atr_w])
            vol_bps = np.divide(
                atr, closes,
                out=np.full_like(atr, np.inf),
                where=closes > 0,
            ) * 10_000
            buy_cond = (closes > trend) & (closes > entry_high) & (vol_bps <= max_vol[:, None])
            return self._atr_trailing_events(closes, atr, atr_w, trail_mult, buy_cond)
        upper, lower, entry, exit_ = values
        closes = self.closes[self.signal_rows]
        resistance = np.stack([self._cached(self._prior_high, v) for v in upper])
        support = np.stack([self._cached(self._prior_low, v) for v in lower])
        return closes > resistance * (1 + entry[:, None] / 10_000), closes < support * (1 - exit_[:, None] / 10_000)

    def actions(self, candidate, grid_cost_floor=1.0):
        buy, sell = self.events(candidate.family, [candidate], grid_cost_floor)
        return self.np.where(buy[0], BUY, self.np.where(sell[0], SELL, HOLD))


def _cost_floor(risk):
    fee = risk.fee_bps / 10_000
    slip = risk.slippage_bps / 10_000
    return ((1 + fee) * (1 + slip)) / ((1 - fee) * (1 - slip))


def _screen(np, features, candidates, risk):
    """Approximate fixed-fraction fills in a matrix bounded by the batch size."""
    opens = features.opens[WARMUP:]
    closes = features.closes[WARMUP:]
    indices = np.arange(len(opens), dtype=np.int32)
    cost_floor = _cost_floor(risk)
    cash_share = 1 - risk.max_position
    invested = risk.max_position / cost_floor
    dd_cap = max(0.0, risk.drawdown_limit * 100.0 - 1.0)
    for family in GRIDS:
        subset = [candidate for candidate in candidates if candidate.family == family]
        if not subset:
            continue
        buy, sell = features.events(family, subset, cost_floor)
        last_buy = np.maximum.accumulate(np.where(buy, indices, -1), axis=1)
        last_sell = np.maximum.accumulate(np.where(sell, indices, -1), axis=1)
        holding = last_buy > last_sell
        previous_holding = np.pad(holding[:, :-1], ((0, 0), (1, 0)))
        entered = holding & ~previous_holding
        exited = ~holding & previous_holding
        entry_index = np.maximum.accumulate(np.where(entered, indices, 0), axis=1)
        entry_open = opens[entry_index]
        realized = np.cumprod(np.where(exited, cash_share + invested * opens / entry_open, 1.0), axis=1)
        equity = realized * np.where(holding, cash_share + invested * closes / entry_open, 1.0)
        peaks = np.maximum(1.0, np.maximum.accumulate(equity, axis=1))
        drawdowns = ((1 - equity / peaks) * 100).max(axis=1)
        returns = (equity[:, -1] - 1) * 100
        round_trips = exited.sum(axis=1)
        scores = np.where(
            drawdowns <= dd_cap,
            returns - drawdowns,
            (returns - drawdowns) - 1_000_000.0 - 10.0 * (drawdowns - dd_cap),
        )
        yield from zip(subset, returns.tolist(), drawdowns.tolist(), round_trips.tolist(), scores.tolist())


class _Cancelled(Exception):
    pass


def _replay(bars, actions, bounds, rules, risk, capital, cancel=None, *, enforce_grid_floor=False):
    """Reuse paper execution, tracking actual filled quantities and fees."""
    portfolio = Portfolio(rules, risk, initial=capital)
    fee_rate = Decimal(str(risk.fee_bps)) / 10_000
    slip_rate = Decimal(str(risk.slippage_bps)) / 10_000
    fees = slippage = bought = sold = Decimal(0)
    last_flat_cash = portfolio.initial
    grid_cost_floor = portfolio.buy_factor / portfolio.sell_factor
    grid_cost_floor_rejected = 0
    start, stop = bounds
    for offset, i in enumerate(range(start, stop)):
        if cancel is not None and offset % 1024 == 0 and cancel():
            raise _Cancelled
        bar = bars[i]
        before = portfolio.quantity
        action = actions[offset]
        if (enforce_grid_floor and action == SELL and before
                and not portfolio.close_requested and not portfolio.locked
                and Decimal(str(bar.open)) <= portfolio.entry * grid_cost_floor):
            action = HOLD
            grid_cost_floor_rejected += 1
        executed = portfolio.execute(action, bar.open)
        if executed != HOLD:
            if executed == BUY:
                quantity = portfolio.quantity
                bought += quantity
                direction = 1
            else:
                quantity = before
                sold += quantity
                last_flat_cash = portfolio.cash
                direction = -1
            market_notional = quantity * Decimal(str(bar.open))
            impact = market_notional * slip_rate
            fees += (market_notional + direction * impact) * fee_rate
            slippage += impact
        portfolio.observe(bar.close)
    mark = bars[stop - 1].close
    return {"initial_eur": capital, **portfolio.summary(mark),
            "fees_eur": round(float(fees), 8), "slippage_eur": round(float(slippage), 8),
            "base_quantity_bought": float(bought), "base_quantity_sold": float(sold),
            "realized_net_pnl_eur": round(float(last_flat_cash - portfolio.initial), 8),
            "unrealized_net_pnl_eur": round(float(portfolio.equity(mark) - last_flat_cash), 8),
            "grid_cost_floor_rejected": grid_cost_floor_rejected}


def _baselines(bars, bounds, rules, risk, capitals, cancel):
    start, stop = bounds
    cash_actions = [HOLD] * (stop - start)
    passive_actions = [BUY] + cash_actions[1:]
    trend_signals = fixed_trend(bars, start, stop - 1)
    trend_actions = [trend_signals.get(i, HOLD) for i in range(start, stop)]
    passive_risk = replace(risk, max_position=1.0, close_stop=1.0, drawdown_limit=1.0)
    return {
        str(capital): {
            "cash": _replay(bars, cash_actions, bounds, rules, risk, capital, cancel),
            "passive": _replay(bars, passive_actions, bounds, rules, passive_risk, capital, cancel),
            "trend_20_80": _replay(bars, trend_actions, bounds, rules, risk, capital, cancel),
        }
        for capital in capitals
    }


def _capital_results(bars, actions, bounds, rules, risk, capitals, baselines, cancel, *, enforce_grid_floor=False):
    results = {}
    for capital in capitals:
        key = str(capital)
        outcome = _replay(bars, actions, bounds, rules, risk, capital, cancel,
                          enforce_grid_floor=enforce_grid_floor)
        above_cash = round(outcome["ending_eur"] - baselines[key]["cash"]["ending_eur"], 8)
        above_passive = round(outcome["ending_eur"] - baselines[key]["passive"]["ending_eur"], 8)
        above_trend = round(outcome["ending_eur"] - baselines[key]["trend_20_80"]["ending_eur"], 8)
        beats_cash_and_passive = (above_cash > 0 and above_passive > 0
                                  and outcome["round_trips"] > 0
                                  and outcome["terminal_minimum_met"]
                                  and not outcome["drawdown_locked"])
        outcome.update({
            "over_cash_eur": above_cash, "over_passive_eur": above_passive, "over_trend_eur": above_trend,
            "beats_both_with_closed_trade": beats_cash_and_passive,
            "beats_all_baselines_with_closed_trade": beats_cash_and_passive and above_trend > 0,
        })
        results[key] = outcome
    return results


def _describe_window(bars, bounds):
    start, stop = bounds
    return {"first_index": start, "last_index": stop - 1,
            "start": bars[start].start, "end": bars[stop - 1].end,
            "bars": stop - start,
            "gaps_between_bars": sum(bars[i].start > bars[i - 1].end for i in range(start + 1, stop))}


def evaluate_swarm(bars, rules, *, candidate_count=100_001, capitals=CAPITALS,
                   selection_capital=25_000, finalist_count=32, holdout_count=4,
                   risk=None, max_screen_bars=2_048, progress=None, cancel=None,
                   claim_holdout=None, holdout_not_before=None):
    """Screen on training, select from validation, then evaluate frozen finalists.

    ``claim_holdout(start, end)`` runs before accessing any final holdout prices.
    Declining the half-open timestamp interval returns only pre-holdout results.
    """
    capitals = tuple(capitals)
    if (not capitals or len(set(capitals)) != len(capitals)
            or any(not isfinite(capital) or capital <= 0 for capital in capitals)
            or selection_capital not in capitals):
        raise ValueError("Ungültige Kapitalszenarien oder ungültiges Auswahlkapital.")
    if any(type(size) is not int or size <= 0 for size in (finalist_count, holdout_count, max_screen_bars)):
        raise ValueError("Ungültige Größe für Vorauswahl, Validierung oder Holdout.")
    registry = iter(candidate_registry(candidate_count))
    first_candidate = next(registry)
    risk = risk or Risk(fee_bps=80, slippage_bps=5)
    if (not 0 <= risk.fee_bps < 10_000 or not 0 <= risk.slippage_bps < 10_000
            or not 0 < risk.max_position <= 1 or not 0 < risk.close_stop <= 1
            or not 0 < risk.drawdown_limit <= 1):
        raise ValueError("Ungültige Kosten oder Risikolimits.")
    rules = {key: str(rules[key]) for key in ("step", "min_base", "min_quote")}
    Portfolio(rules, risk, initial=selection_capital)
    bars = tuple(bars)
    if any(bars[i].start < bars[i - 1].end for i in range(1, len(bars))):
        raise ValueError("Kerzen müssen chronologisch und überschneidungsfrei sein.")
    # Normalize keys for the selected numeric value even if supplied as e.g. 25000.0.
    selection_key = next(str(capital) for capital in capitals if capital == selection_capital)
    counts = {"requested": candidate_count, "screened": 0, "screen_with_round_trips": 0,
              "screen_discarded": 0, "selected_for_exact": 0, "train_evaluated": 0,
              "validation_evaluated": 0, "finalists_evaluated": 0, "holdout_evaluated": 0}
    families = {family: {"screened": 0, "with_screen_round_trips": 0,
                         "finalists_evaluated": 0, "holdout_evaluated": 0}
                for family in GRIDS}
    report = {
        "status": "INSUFFICIENT_DATA", "counts": counts, "splits": {},
        "families": families,
        "costs": asdict(risk), "market_rules": rules, "capitals_eur": list(capitals),
        "selection_capital_eur": selection_capital, "baselines": {},
        "finalists": [], "holdout_selection": [], "holdout": [],
        "holdout_claimed": None, "execution_promotion": False,
        "skipped_families": dict(SKIPPED_FAMILIES),
        "assumptions": {
            "split": f"60/20/20 chronologisch, erste {WARMUP} Kerzen als Aufwärmphase. Ein späteres frisches Fenster braucht mindestens {MIN_HOLDOUT_BARS} Kerzen.",
            "screen": "Jüngste begrenzte Trainingskerzen, fraktionale Stücke und Fixkosten; ohne Mindestorder und Stopps.",
            "screen_rank": "Nettorendite minus maximaler Drawdown mit Drawdown-Grenzwertstrafe, mindestens ein abgeschlossener Umlauf.",
            "selection": "Wenn genug Plätze bestehen, erhält jede geeignete Familie einen Platz im Replay und Abschlusstest. Die übrige Auswahl folgt dem Validierungsmehrwert über den Baselines bei festem Auswahlkapital. Abschlusstest setzt Trainings- und Validierungsumlauf voraus.",
            "execution": "Signal am vorherigen Schluss, simulierte Ausführung am nächsten beobachteten Open mit Mindestorder und Rundung.",
            "spot_grid": "Eine Tranche zwischen benachbarten ATR-Grid-Stufen, ohne ruhende Limits oder Intrabar-Fills. Grid und reguläre Verkäufe prüfen die Kosten für Kauf und Verkauf. Risikoausstiege bleiben aktiv.",
            "liquidity": "Fixe Slippage; Kerzen belegen weder Auftragstiefe noch verfügbare Stückzahl am Open.",
            "cost_stress": "Im Abschlusstest werden die eingefrorenen Kandidaten und ihre Baselines mit doppelten Gebühren und doppelter Slippage, jeweils mindestens 20 Basispunkten, erneut ausgewertet. Die Auswahl und die Basiskriterien bleiben unverändert.",
            "terminal_equity": "Offene Positionen zum letzten Schluss nach geschätzten Verkaufskosten bewertet. Kein angenommener Schlussverkauf.",
            "capital": "Jeder Abschnitt und jedes Kapital starten mit eigenem Cash; passives Halten investiert bis zu 100 %.",
        },
    }
    if len(bars) < MIN_BARS:
        report["reason"] = f"Mindestens {MIN_BARS} abgeschlossene Kerzen erforderlich."
        return report
    try:
        import numpy as np
    except ImportError:
        report.update(status="DEPENDENCY_UNAVAILABLE", reason="NumPy ist in der aktuellen Python-Umgebung nicht verfügbar.")
        return report

    split_train = len(bars) * 3 // 5
    split_valid = len(bars) * 4 // 5
    if holdout_not_before is not None:
        fresh_start = bisect_left(bars, holdout_not_before, key=lambda bar: bar.start)
        if split_valid < fresh_start <= len(bars) - MIN_HOLDOUT_BARS:
            split_valid = fresh_start
            split_train = split_valid * 3 // 4
    train, validation, holdout = (WARMUP, split_train), (split_train, split_valid), (split_valid, len(bars))
    screen = max(WARMUP, split_train - max_screen_bars), split_train
    report["splits"] = {name: _describe_window(bars, bounds) for name, bounds in
                        zip(("screen", "train", "validation", "final_holdout"), (screen, train, validation, holdout))}

    def emit(stage, completed, total, percent):
        if progress is not None:
            progress({"stage": stage, "completed": completed, "total": total,
                      "percent": round(percent, 2), "counts": counts.copy()})

    def check_cancel():
        if cancel is not None and cancel():
            raise _Cancelled

    try:
        check_cancel()
        features = _Features(np, bars, *screen)
        ranking = []
        family_leaders = {}
        dd_cap = max(0.0, risk.drawdown_limit * 100.0 - 1.0)
        batch = [first_candidate, *islice(registry, SCREEN_BATCH - 1)]
        last_progress = -1
        while batch:
            check_cancel()
            for candidate, ret, drawdown, cycles, score in _screen(np, features, batch, risk):
                family_counts = families[candidate.family]
                family_counts["screened"] += 1
                if cycles <= 0:
                    continue
                counts["screen_with_round_trips"] += 1
                family_counts["with_screen_round_trips"] += 1
                if not isfinite(ret) or not isfinite(drawdown) or not isfinite(score):
                    continue
                item = (drawdown <= dd_cap, score, candidate.key, candidate, ret, drawdown, cycles)
                leader = family_leaders.get(candidate.family)
                if leader is None or item[:3] > leader[:3]:
                    family_leaders[candidate.family] = item
                if len(ranking) < finalist_count:
                    heappush(ranking, item)
                else:
                    heappushpop(ranking, item)
            counts["screened"] += len(batch)
            counts["screen_discarded"] = counts["screened"] - len(ranking)
            percent = 75 * counts["screened"] / candidate_count
            if int(percent) > last_progress:
                emit("screen", counts["screened"], candidate_count, percent)
                last_progress = int(percent)
            batch = list(islice(registry, SCREEN_BATCH))
        del features

        check_cancel()
        if finalist_count >= len(family_leaders):
            reserved = {item[2] for item in family_leaders.values()}
            remaining = sorted((item for item in ranking if item[2] not in reserved), reverse=True)
            ranking = list(family_leaders.values()) + remaining[:finalist_count - len(reserved)]
        counts["selected_for_exact"] = len(ranking)
        for name, bounds in (("train", train), ("validation", validation)):
            report["baselines"][name] = _baselines(bars, bounds, rules, risk, capitals, cancel)
        if not ranking:
            report.update(status="NO_FINALISTS", reason="Die Vorauswahl ergab keinen Kandidaten mit simuliertem Umlauf.")
            return report

        train_features = _Features(np, bars, *train)
        validation_features = _Features(np, bars, *validation)
        candidates = {}
        cost_floor = _cost_floor(risk)
        for _, score, _, candidate, ret, drawdown, cycles in sorted(ranking, reverse=True):
            check_cancel()
            candidates[candidate.key] = candidate
            row = candidate.describe()
            row["screen"] = {"score": round(score, 6), "return_pct": round(ret, 6),
                             "max_drawdown_pct": round(drawdown, 6), "round_trips": cycles}
            for name, bounds, features in (("train", train, train_features),
                                           ("validation", validation, validation_features)):
                actions = features.actions(candidate, cost_floor)
                row[name] = _capital_results(bars, actions, bounds, rules, risk,
                                             capitals, report["baselines"][name], cancel,
                                             enforce_grid_floor=candidate.family == "spot_grid")
                counts[f"{name}_evaluated"] += 1
            report["finalists"].append(row)
            counts["finalists_evaluated"] += 1
            families[candidate.family]["finalists_evaluated"] += 1
            emit("validation", counts["validation_evaluated"], len(ranking),
                 75 + 19 * counts["validation_evaluated"] / len(ranking))
        del train_features, validation_features, features

        key_25 = next((str(capital) for capital in capitals if capital == 25), None)

        def rank_validation(row):
            training = row["train"][selection_key]
            result = row["validation"][selection_key]
            joint_pass = all(
                period["beats_all_baselines_with_closed_trade"]
                and period["realized_net_pnl_eur"] > 0
                and not period["drawdown_locked"]
                for period in (training, result)
            )
            clean_both = all(
                period["round_trips"] > 0
                and not period["drawdown_locked"]
                and period["realized_net_pnl_eur"] > 0
                for period in (training, result)
            )
            completed = training["round_trips"] > 0 and result["round_trips"] > 0
            viable_25 = (False, False)
            if key_25 is not None:
                train_25 = row["train"][key_25]
                val_25 = row["validation"][key_25]
                pass_25 = all(
                    period["beats_all_baselines_with_closed_trade"]
                    and period["realized_net_pnl_eur"] > 0
                    and not period["drawdown_locked"]
                    for period in (train_25, val_25)
                )
                clean_25 = all(
                    period["round_trips"] > 0
                    and not period["drawdown_locked"]
                    and period["realized_net_pnl_eur"] > 0
                    for period in (train_25, val_25)
                )
                viable_25 = (pass_25, clean_25)
            margin = min(result["over_cash_eur"], result["over_passive_eur"], result["over_trend_eur"])
            return joint_pass, clean_both, completed, viable_25, margin, -result["max_drawdown_pct"], row["key"]

        report["finalists"].sort(key=rank_validation, reverse=True)
        eligible = [row for row in report["finalists"] if rank_validation(row)[2]]
        leaders = {}
        for row in eligible:
            leaders.setdefault(row["family"], row)
        if holdout_count >= len(leaders):
            reserved = {row["key"] for row in leaders.values()}
            remaining = [row for row in eligible if row["key"] not in reserved]
            selected = list(leaders.values()) + remaining[:holdout_count - len(reserved)]
        else:
            selected = eligible[:holdout_count]
        report["holdout_selection"] = [row["key"] for row in selected]
        if not selected:
            report.update(status="NO_HOLDOUT_CANDIDATES", reason="Am Auswahlkapital gab es keinen Kandidaten mit abgeschlossenen Trainings- und Validierungsumläufen.")
            return report

        check_cancel()
        if holdout_not_before is not None and bars[holdout[0]].start < holdout_not_before:
            report.update(status="HOLDOUT_WITHHELD", holdout_claimed=False,
                          reason=f"Nach dem letzten Abschlusstest liegen weniger als {MIN_HOLDOUT_BARS} frische Tageskerzen vor.")
            return report
        if claim_holdout is not None:
            window = report["splits"]["final_holdout"]
            report["holdout_claimed"] = bool(claim_holdout(window["start"], window["end"]))
            if not report["holdout_claimed"]:
                report.update(status="HOLDOUT_WITHHELD", reason="Das finale Zeitfenster ist für eine unabhängige Prüfung nicht freigegeben.")
                return report
        final_features = _Features(np, bars, *holdout)
        baseline = _baselines(bars, holdout, rules, risk, capitals, cancel)
        report["baselines"]["final_holdout"] = baseline
        stress_risk = replace(risk,
                              fee_bps=min(9_999, max(20, 2 * risk.fee_bps)),
                              slippage_bps=min(9_999, max(20, 2 * risk.slippage_bps)))
        stress_floor = _cost_floor(stress_risk)
        stress_baseline = _baselines(bars, holdout, rules, stress_risk, capitals, cancel)
        report["stress_costs"] = asdict(stress_risk)
        report["baselines"]["final_holdout_stress"] = stress_baseline
        for row in selected:
            check_cancel()
            candidate = candidates[row["key"]]
            actions = final_features.actions(candidate, cost_floor)
            grid = candidate.family == "spot_grid"
            results = _capital_results(bars, actions, holdout, rules, risk, capitals, baseline, cancel,
                                       enforce_grid_floor=grid)
            stress_actions = final_features.actions(candidate, stress_floor) if grid else actions
            stress_results = _capital_results(bars, stress_actions, holdout, rules, stress_risk, capitals,
                                              stress_baseline, cancel, enforce_grid_floor=grid)
            evidence = {
                key: all(period["beats_all_baselines_with_closed_trade"] and period["realized_net_pnl_eur"] > 0
                         for period in
                         (row["train"][key], row["validation"][key], result))
                for key, result in results.items()
            }
            report["holdout"].append({**candidate.describe(), "results": results, "stress_results": stress_results,
                                      "paper_evidence": evidence})
            counts["holdout_evaluated"] += 1
            families[candidate.family]["holdout_evaluated"] += 1
            emit("holdout", counts["holdout_evaluated"], len(selected),
                 94 + 6 * counts["holdout_evaluated"] / len(selected))
        report["status"] = "COMPLETE"
    except _Cancelled:
        report["status"] = "CANCELLED"
    return report
