"""EUR spot arbitrage simulator. Every fill uses prefunded venue balances."""
import json
import sqlite3
from collections import deque
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import permutations
from math import gcd, isfinite, lcm
from pathlib import Path
from time import time

ZERO = Decimal(0)
ONE = Decimal(1)
BPS = Decimal(10_000)
INITIAL = Decimal(25)
MAX_AGE = 4.0
MAX_SKEW = 1.75
CONFIRM_WINDOW = 4.0
CALIBRATION_WINDOW = 240
CALIBRATION_MIN = 24
WATCH_FEES_BPS = {"Kraken": 80, "Coinbase": 60, "Bitvavo": 25, "Binance": 10}


@dataclass(frozen=True)
class Quote:
    venue: str
    symbol: str
    ts: float
    bid: Decimal
    ask: Decimal
    bid_size: Decimal
    ask_size: Decimal
    min_base: Decimal
    min_quote: Decimal
    step: Decimal

    @classmethod
    def parse(cls, raw, now):
        ts = float(raw["ts"])
        values = [Decimal(str(raw[field])) for field in (
            "bid", "ask", "bid_size", "ask_size", "min_base", "min_quote", "step")]
        if (not 0 <= now - ts <= MAX_AGE
                or any(not value.is_finite() or value < ZERO for value in values)
                or not ZERO < values[0] <= values[1]
                or any(value <= ZERO for value in (*values[2:5], values[-1]))):
            raise ValueError("Preis, Menge oder Mindestgröße ungültig")
        return cls(raw["venue"], raw["symbol"], ts, *values)

    def supports(self, qty, price):
        return qty >= self.min_base and qty * price >= self.min_quote


@dataclass(frozen=True)
class Opportunity:
    buy: Quote
    sell: Quote
    quantity: Decimal
    buy_unit: Decimal
    sell_unit: Decimal
    reason: str

    @property
    def key(self):
        return self.buy.symbol, self.buy.venue, self.sell.venue

    @property
    def net(self):
        return self.quantity * (self.sell_unit - self.buy_unit)

    def view(self):
        symbol, buy, sell = self.key
        return dict(symbol=symbol, buy=buy, sell=sell, quantity=float(self.quantity),
                    cost_eur=float(self.quantity * self.buy_unit),
                    proceeds_eur=float(self.quantity * self.sell_unit),
                    net_eur=float(self.net), eligible=not self.reason,
                    net_bps=float((self.sell_unit / self.buy_unit - ONE) * BPS),
                    reason=self.reason or "Nach Kosten handelbar")


def common_step(first, second):
    a, b = first.as_integer_ratio()
    c, d = second.as_integer_ratio()
    return Decimal(lcm(a, c)) / Decimal(gcd(b, d))


def down(qty, step):
    return (qty // step) * step


class PaperArbitrage:
    """Caller serializes access. SQLite commits inventory changes and the fill together."""

    def __init__(self, path: Path, fee_bps, *, seed_symbol="BTC", seed_venue="Coinbase",
                 slippage_bps=5, min_net_bps=10, capital_eur=INITIAL):
        self.path = Path(path)
        self.fees = {venue: Decimal(str(rate)) / BPS for venue, rate in fee_bps.items()}
        self.slippage = Decimal(str(slippage_bps)) / BPS
        self.net_floor = Decimal(str(min_net_bps)) / BPS
        self.seed_symbol = seed_symbol
        if seed_venue not in self.fees or len(self.fees) < 2:
            raise ValueError("Mindestens zwei konfigurierte Börsen erforderlich")
        self.seed_venue = seed_venue
        self.pending = None
        self.preference = None
        self.opportunities = []
        self.observations = []
        self.calibration = {}
        self.historical_buffers = {}
        self.previous = {}
        self.quotes = {}
        self.last_history = 0.0
        target = Decimal(str(capital_eur))
        if not target.is_finite() or target < INITIAL:
            raise ValueError("Spielgeld mindestens 25 EUR erforderlich")
        self.configured_capital = target
        seed_balances = {name: {"cash": str(INITIAL / len(self.fees)), "assets": {}}
                         for name in self.fees}
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS paper_state "
                       "(id INTEGER PRIMARY KEY CHECK (id=1), balances TEXT, seeded INTEGER)")
            db.execute("CREATE TABLE IF NOT EXISTS paper_fills "
                       "(id INTEGER PRIMARY KEY, ts REAL, payload TEXT, net_eur REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS paper_equity "
                       "(ts INTEGER PRIMARY KEY, equity_eur REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS paper_funding "
                       "(id INTEGER PRIMARY KEY, ts REAL NOT NULL, amount_eur TEXT NOT NULL)")
            db.execute("INSERT OR IGNORE INTO paper_state VALUES (1, ?, 0)",
                       (json.dumps(seed_balances),))
            balances, seeded = db.execute(
                "SELECT balances, seeded FROM paper_state WHERE id=1").fetchone()
            self.balances = self._decode_balances(balances)
            if self.balances.keys() != self.fees.keys():
                raise ValueError("Gespeicherte Paper-Börsen stimmen nicht mit der Konfiguration überein")
            self.funding = [(ts, Decimal(amount)) for ts, amount in db.execute(
                "SELECT ts, amount_eur FROM paper_funding ORDER BY ts, id")]
            fills = db.execute("SELECT COUNT(*) FROM paper_fills").fetchone()[0]
            if not self.funding and not seeded and not fills:
                # A brand-new ledger starts at the configured amount instead of
                # being opened at 25 EUR and topped up on the next start.
                if target > INITIAL:
                    for row in self.balances.values():
                        row["cash"] += (target - INITIAL) / len(self.fees)
                    ts = time()
                    db.execute("UPDATE paper_state SET balances=? WHERE id=1",
                               (json.dumps(self.balances, default=str),))
                    db.execute("INSERT INTO paper_funding(ts, amount_eur) VALUES (?, ?)",
                               (ts, str(target - INITIAL)))
                    self.funding.append((ts, target - INITIAL))
            # Existing accounts keep their actual balance: no automatic top-up,
            # no reset and no rebooking of old positions.
            self.capital = INITIAL + sum(amount for _, amount in self.funding)
        self.seeded = bool(seeded)

    @staticmethod
    def _decode_balances(raw):
        return {venue: {"cash": Decimal(row["cash"]),
                        "assets": {s: Decimal(qty) for s, qty in row["assets"].items()}}
                for venue, row in json.loads(raw).items()}

    def _buy_price(self, quote):
        return quote.ask * (ONE + self.slippage)

    def _sell_price(self, quote):
        return quote.bid * (ONE - self.slippage)

    def _opportunity(self, buy, sell):
        buy_price = self._buy_price(buy)
        sell_price = self._sell_price(sell)
        buy_unit = buy_price * (ONE + self.fees[buy.venue])
        sell_unit = sell_price * (ONE - self.fees[sell.venue])
        cash = self.balances[buy.venue]["cash"]
        available = self.balances[sell.venue]["assets"].get(sell.symbol, ZERO)
        qty = down(min(buy.ask_size, sell.bid_size, cash / buy_unit, available),
                   common_step(buy.step, sell.step))

        reason = ""
        if abs(buy.ts - sell.ts) > MAX_SKEW:
            reason = "Kurse zeitlich zu weit auseinander"
        elif sell_unit <= buy_unit * (ONE + self._buffer((buy.symbol, buy.venue, sell.venue))):
            reason = "Gebühren und Puffer"
        elif available == ZERO:
            reason = "Kein Bestand am Verkaufsort"
        elif cash == ZERO:
            reason = "EUR am Kaufort fehlen"
        elif not (buy.supports(qty, buy.ask) and sell.supports(qty, sell_price)):
            reason = "Mindestwert oder verfügbare Menge"
        return Opportunity(buy, sell, qty, buy_unit, sell_unit, reason)

    def _extra(self, key):
        samples = self.calibration.get(key)
        if not samples or len(samples) < CALIBRATION_MIN:
            return ZERO
        ordered = sorted(samples)
        p95 = ordered[(len(ordered) * 95 + 99) // 100 - 1]
        return max(ZERO, p95 - 2 * self.slippage)

    def _buffer(self, key):
        return max(self.net_floor + self._extra(key), self.historical_buffers.get(key, ZERO))

    def load_historical_buffers(self, report):
        """Use the earlier training partition as a conservative floor."""
        results = report.get("results")
        if (report.get("evidence") not in {"quote_replay", "quote_replay_partial"}
                or report.get("persisted") is False or not isinstance(results, dict)):
            return
        buffers = {}
        for market, routes in results.items():
            if not isinstance(market, str) or not market.endswith("-EUR") or not isinstance(routes, dict):
                continue
            for buy, sell in permutations(self.fees, 2):
                route = routes.get(f"{buy.lower()}_to_{sell.lower()}", {})
                if not isinstance(route, dict) or not route.get("holdout", {}).get("paired_delay_rows"):
                    continue
                bps = route.get("calibrated_buffer_bps")
                if type(bps) in (int, float) and 0 <= bps <= 10_000:
                    buffers[(market.removesuffix("-EUR"), buy, sell)] = Decimal(str(bps)) / BPS
        self.historical_buffers = buffers

    def _learn(self, candidates):
        for item in candidates:
            buy, sell = item.buy, item.sell
            if abs(buy.ts - sell.ts) > MAX_SKEW:
                continue
            last = self.previous.get(item.key)
            if last is not None:
                old_buy, old_sell = last
                if buy.ts <= old_buy.ts or sell.ts <= old_sell.ts:
                    continue
                if max(buy.ts - old_buy.ts, sell.ts - old_sell.ts) <= CONFIRM_WINDOW:
                    adverse = max(ZERO, buy.ask / old_buy.ask - ONE)
                    adverse += max(ZERO, ONE - sell.bid / old_sell.bid)
                    self.calibration.setdefault(item.key, deque(maxlen=CALIBRATION_WINDOW)).append(adverse)
            self.previous[item.key] = buy, sell

    def calibration_snapshot(self):
        return dict(samples=sum(map(len, self.calibration.values())),
                    routes=len(self.calibration),
                    historical_routes=len(self.historical_buffers),
                    max_extra_bps=float(max(map(self._extra, self.calibration), default=ZERO) * BPS))

    def _commit(self, balances, now, *, fill=None):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE paper_state SET balances=?, seeded=1 WHERE id=1",
                       (json.dumps(balances, default=str),))
            if fill is not None:
                db.execute("INSERT INTO paper_fills(ts, payload, net_eur) VALUES (?, ?, ?)",
                           (now, json.dumps(fill), fill["net_eur"]))
        self.balances = balances
        self.seeded = True

    def _copy_balances(self):
        return {venue: {"cash": row["cash"], "assets": dict(row["assets"])}
                for venue, row in self.balances.items()}

    def _seed(self, grouped, now):
        sell = self.quotes.get((self.seed_venue, self.seed_symbol))
        if not sell:
            return
        for peer in grouped.get(self.seed_symbol, []):
            if peer.venue == sell.venue or abs(peer.ts - sell.ts) > MAX_SKEW:
                continue
            cost_unit = self._buy_price(sell) * (ONE + self.fees[sell.venue])
            peer_unit = self._buy_price(peer) * (ONE + self.fees[peer.venue])
            step = common_step(sell.step, peer.step)
            qty = down(min(sell.ask_size, self.balances[sell.venue]["cash"] / cost_unit,
                           self.balances[peer.venue]["cash"] / peer_unit), step)
            if (sell.supports(qty, min(sell.ask, self._sell_price(sell)))
                    and peer.supports(qty, peer.ask)):
                balances = self._copy_balances()
                balances[sell.venue]["cash"] -= qty * cost_unit
                balances[sell.venue]["assets"][sell.symbol] = qty
                self._commit(balances, now)
                return

    def _execute(self, opportunity, now):
        symbol, buy, sell = opportunity.key
        qty = opportunity.quantity
        balances = self._copy_balances()
        balances[buy]["cash"] -= qty * opportunity.buy_unit
        balances[sell]["cash"] += qty * opportunity.sell_unit
        balances[buy]["assets"][symbol] = balances[buy]["assets"].get(symbol, ZERO) + qty
        balances[sell]["assets"][symbol] -= qty
        fill = opportunity.view()
        fill["ts"] = now
        self._commit(balances, now, fill=fill)

    def _advance(self, candidates, now):
        if self.pending is not None:
            old, since = self.pending
            candidate = next((item for item in candidates if item.key == old.key), None)
            if (candidate is not None and not candidate.reason and now - since <= CONFIRM_WINDOW):
                buy_new = candidate.buy.ts > old.buy.ts
                sell_new = candidate.sell.ts > old.sell.ts
                if not (buy_new and sell_new):
                    return
                if (candidate.quantity >= old.quantity and candidate.buy_unit <= old.buy_unit
                        and candidate.sell_unit >= old.sell_unit):
                    confirmed = Opportunity(candidate.buy, candidate.sell, old.quantity,
                                            candidate.buy_unit, candidate.sell_unit, "")
                    self._execute(confirmed, now)
                    self.pending = None
                    return
            self.pending = None
        preference, until = self.preference or (None, 0)
        best = next((item for item in candidates if not item.reason and item.key == preference
                     and now <= until), None)
        if best is None:
            best = next((item for item in candidates if not item.reason), None)
        if best:
            self.pending = best, now

    def _observe(self, quotes):
        fee = {venue: Decimal(bps) / BPS for venue, bps in WATCH_FEES_BPS.items()} | self.fees
        grouped = {}
        for quote in quotes:
            grouped.setdefault(quote.symbol, []).append(quote)
        rows = []
        for group in grouped.values():
            for buy, sell in permutations(group, 2):
                if ((buy.venue in self.fees and sell.venue in self.fees)
                        or abs(buy.ts - sell.ts) > MAX_SKEW or sell.bid <= buy.ask):
                    continue
                gross = (sell.bid / buy.ask - ONE) * BPS
                net = None
                if buy.venue in fee and sell.venue in fee:
                    cost = self._buy_price(buy) * (ONE + fee[buy.venue])
                    proceeds = self._sell_price(sell) * (ONE - fee[sell.venue])
                    net = float((proceeds / cost - ONE) * BPS)
                rows.append(dict(symbol=buy.symbol, buy=buy.venue, sell=sell.venue,
                                 gross_bps=float(gross), net_bps=net))
        rows.sort(key=lambda row: row["net_bps"] if row["net_bps"] is not None else
                  row["gross_bps"], reverse=True)
        return rows[:30]

    def _equity(self):
        total = sum(row["cash"] for row in self.balances.values())
        for venue, row in self.balances.items():
            for symbol, qty in row["assets"].items():
                if qty <= ZERO:
                    continue
                quote = self.quotes.get((venue, symbol))
                if quote is None or quote.bid_size < qty:
                    return None
                total += qty * self._sell_price(quote) * (ONE - self.fees[venue])
        return float(total)

    def update(self, raw_quotes, now, *, running):
        self.quotes = {}
        live = {}
        for raw in raw_quotes:
            try:
                quote = Quote.parse(raw, now)
            except (KeyError, ValueError, TypeError, InvalidOperation):
                continue
            live[(quote.venue, quote.symbol)] = quote
        self.quotes = {key: quote for key, quote in live.items() if quote.venue in self.fees}
        self.observations = self._observe(live.values())
        grouped = {}
        for quote in self.quotes.values():
            grouped.setdefault(quote.symbol, []).append(quote)
        if running and not self.seeded:
            self._seed(grouped, now)
        candidates = [self._opportunity(buy, sell) for quotes in grouped.values()
                      for buy, sell in permutations(quotes, 2)]
        candidates.sort(key=lambda item: (not item.reason, item.net,
                                          item.sell_unit / item.buy_unit), reverse=True)
        if running and self.seeded:
            self._advance(candidates, now)
        else:
            self.pending = None
        # A fill can change which direction is funded.
        self.opportunities = [self._opportunity(item.buy, item.sell).view() for item in candidates]
        self._learn(candidates)
        equity = self._equity()
        if equity is not None and now - self.last_history >= 10:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("INSERT OR IGNORE INTO paper_equity VALUES (?, ?)", (int(now), equity))
                db.execute("DELETE FROM paper_equity WHERE ts < ?", (int(now) - 86_400,))
            self.last_history = now

    @staticmethod
    def _drawdown(history, equity):
        series = [float(row["equity_eur"]) for row in history
                  if isinstance(row.get("equity_eur"), (int, float)) and isfinite(row["equity_eur"])]
        if equity is not None and isfinite(equity):
            series.append(float(equity))
        if not series:
            return 0.0, 0.0
        peak = series[0]
        max_dd_eur = 0.0
        max_dd_pct = 0.0
        for value in series:
            if value > peak:
                peak = value
            dd_eur = peak - value
            if dd_eur > max_dd_eur:
                max_dd_eur = dd_eur
            if peak > 0:
                dd_pct = (dd_eur / peak) * 100.0
                if dd_pct > max_dd_pct:
                    max_dd_pct = dd_pct
        return round(max_dd_eur, 6), round(max_dd_pct, 6)

    def snapshot(self):
        with closing(sqlite3.connect(self.path)) as db:
            realized, count = db.execute("SELECT COALESCE(SUM(net_eur), 0), COUNT(*) "
                                         "FROM paper_fills").fetchone()
            trades = [json.loads(row[0]) for row in db.execute(
                "SELECT payload FROM paper_fills ORDER BY id DESC LIMIT 40")]
            history = [dict(ts=ts, equity_eur=equity) for ts, equity in reversed(db.execute(
                "SELECT ts, equity_eur FROM paper_equity ORDER BY ts DESC LIMIT 360").fetchall())]
        equity = self._equity()
        contributions = float(self.capital - INITIAL)
        adjusted = [{"equity_eur": row["equity_eur"] - sum(
            float(amount) for ts, amount in self.funding if int(ts) <= row["ts"]
        )} for row in history]
        max_dd_eur, max_dd_pct = self._drawdown(adjusted, equity - contributions if equity is not None else None)
        blocked_by_cost_count = sum(1 for item in self.opportunities
                                    if item.get("reason") == "Gebühren und Puffer")
        return dict(initial_eur=float(self.capital), equity_eur=equity, realized_eur=realized,
                    configured_capital_eur=float(self.configured_capital),
                    capital_mismatch_eur=float(self.configured_capital - self.capital),
                    funding=[{"ts": float(ts), "amount_eur": float(amount)} for ts, amount in self.funding],
                    pnl_eur=equity - float(self.capital) if equity is not None else None,
                    cash_eur=float(sum(row["cash"] for row in self.balances.values())),
                    trade_count=count, seeded=self.seeded, seed_symbol=self.seed_symbol,
                    seed_venue=self.seed_venue, history=history, trades=trades,
                    max_drawdown_pct=max_dd_pct, max_drawdown_eur=max_dd_eur,
                    blocked_by_cost_count=blocked_by_cost_count,
                    balances=[dict(venue=name, cash_eur=float(row["cash"]),
                                   assets={symbol: float(qty) for symbol, qty in row["assets"].items()
                                           if qty > ZERO})
                              for name, row in self.balances.items()])
