"""Live tick loop for the multi-quote paper account.

``MultiQuotePaper`` already stores separate EUR/USDT/USDC balances. This module
turns a stream of market prices into small paper positions: it plans one ticket
per market, converts quote cash from EUR when needed, takes profit or stops out
and never asks an exchange for anything.
"""
from __future__ import annotations

import math
from time import time

from multi_quote_paper import QUOTES
from universe import STABLES

DEFAULT_TAKE_PROFIT_BPS = 250
DEFAULT_STOP_BPS = 150


def is_cash_like(symbol):
    """Stablecoins and fiat tokens are cash, not assets for a new ticket.

    A round trip in a pegged token only pays fees: it cannot reach the take
    profit, occupies a position slot and its mark often goes stale. Exits stay
    allowed, entries are skipped.
    """
    if not isinstance(symbol, str) or not symbol:
        return False
    base = symbol.upper()
    for suffix in QUOTES:
        if base.endswith(suffix) and len(base) > len(suffix):
            base = base[:-len(suffix)]
            break
    return base in STABLES


def _price(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


class LiveMultiQuote:
    """Small-ticket paper execution driven by tick prices."""

    def __init__(self, account, *, budget_eur=100.0, max_positions=200, max_share=0.05,
                 min_ticket=1.0, take_profit_bps=DEFAULT_TAKE_PROFIT_BPS,
                 stop_bps=DEFAULT_STOP_BPS, cooldown_seconds=300.0,
                 convert_min_eur=5.0, max_exposure_share=0.8):
        if not 0 < float(budget_eur) <= 1_000_000:
            raise ValueError("Budget muss zwischen 0 und 1.000.000 EUR liegen.")
        if take_profit_bps <= 0 or stop_bps <= 0:
            raise ValueError("Take-Profit und Stop müssen positiv sein.")
        self.account = account
        self.budget_eur = float(budget_eur)
        self.max_positions = max(1, min(int(max_positions), 400))
        self.max_share = max(0.01, min(float(max_share), 1.0))
        self.min_ticket = max(0.1, float(min_ticket))
        self.take_profit_bps = float(take_profit_bps)
        self.stop_bps = float(stop_bps)
        self.cooldown = max(0.0, float(cooldown_seconds))
        self.convert_min_eur = max(1.0, float(convert_min_eur))
        self.exposure_share = max(0.1, min(float(max_exposure_share), 1.0))
        # Keep a cash reserve so the loop can still act after a full first tick.
        self.max_exposure_eur = self.budget_eur * self.exposure_share
        self.watch = {}
        self.last_entry = 0.0
        self.opened = 0
        self.closed = 0
        self.last_error = None

    def watch_market(self, market, quote, symbol, price, *, score=1.0):
        """Register a tradable market with its current quote price."""
        value = _price(price)
        if quote not in QUOTES or value is None or not isinstance(market, str):
            return False
        self.watch[market] = {"market": market, "quote": quote, "symbol": symbol,
                              "price": value, "score": max(1.0, float(score or 1.0))}
        return True

    def capital_eur(self):
        """Actual start capital of the ledger; the configured target is only a default."""
        deposited = self.account.deposited_eur()
        return deposited if deposited > 0 else self.budget_eur

    def _ticket(self):
        return max(self.min_ticket, round(self.capital_eur() * self.max_share, 2))

    def _ensure_cash(self, quote, needed_quote):
        balances = self.account.balances()
        if balances.get(quote, 0.0) + 1e-9 >= needed_quote:
            return True
        missing_quote = needed_quote - balances.get(quote, 0.0)
        # The conversion itself costs a fee, so the EUR amount must cover it.
        required_source = missing_quote * self.account.fx[quote] / (1 - self.account.fee)
        if required_source < self.convert_min_eur:
            return False
        eur = balances.get("EUR", 0.0)
        if eur + 1e-9 < required_source:
            return False
        source_amount = math.ceil(min(eur, required_source) * 100) / 100
        self.account.convert("EUR", quote, source_amount)
        return self.account.balances().get(quote, 0.0) + 1e-9 >= needed_quote

    def fund(self, amount_eur):
        """Deposit starting capital exactly once, recorded in the ledger.

        Existing accounts keep their actual balance. An account that lost all
        cash and inventory is not refilled: only a ledger without any deposit,
        trade or position receives the configured starting capital.
        """
        balances = self.account.balances()
        if self.account.has_activity():
            return {"funded": False, "balances": balances, "deposited_eur": self.account.deposited_eur()}
        self.account.deposit("EUR", float(amount_eur))
        self.max_exposure_eur = self.capital_eur() * self.exposure_share
        return {"funded": True, "balances": self.account.balances(),
                "deposited_eur": self.account.deposited_eur()}

    def _exits(self, prices, now):
        closed = []
        snapshot = self.account.snapshot(prices)
        for position in snapshot["positions"]:
            market = position["market"]
            entry = position["avg_price_quote"]
            price = position["price_quote"]
            change_bps = (price / entry - 1) * 10_000 if entry else 0.0
            if change_bps >= self.take_profit_bps or change_bps <= -self.stop_bps:
                try:
                    result = self.account.sell(market, price)
                except ValueError as exc:
                    self.last_error = f"{type(exc).__name__}: {exc}"[:200]
                    continue
                self.closed += 1
                closed.append({"market": market, "reason": "take_profit" if change_bps > 0 else "stop",
                               "change_bps": round(change_bps, 2), **result})
        return closed

    def tick(self, prices, now=None, *, asks=None):
        """Mark, exit and enter once per call. Returns a compact report."""
        now = float(now if now is not None else time())
        marks = {market: _price(price) for market, price in (prices or {}).items()}
        marks = {market: price for market, price in marks.items() if price is not None}
        offers = marks if asks is None else asks
        for market, row in self.watch.items():
            if market in marks:
                row["price"] = marks[market]
        snapshot = self.account.snapshot(marks)
        open_markets = {position["market"] for position in snapshot["positions"]}
        closed = self._exits(marks, now)
        opened = []
        cooling = now - self.last_entry < self.cooldown
        if not cooling and len(open_markets) < self.max_positions:
            candidates = sorted(
                (row for market, row in self.watch.items()
                 if market not in open_markets and market in marks and market in offers
                 and not is_cash_like(row["symbol"])),
                key=lambda row: (-row["score"], row["market"]),
            )
            ticket_eur = self._ticket()
            for row in candidates:
                if (len(open_markets) >= self.max_positions
                        or len(open_markets) * ticket_eur + ticket_eur > self.max_exposure_eur):
                    break
                quote = row["quote"]
                amount_quote = ticket_eur / self.account.fx[quote]
                if not self._ensure_cash(quote, amount_quote):
                    continue
                try:
                    result = self.account.buy(row["market"], quote, row["symbol"],
                                              ticket_eur, offers[row["market"]])
                except ValueError as exc:
                    self.last_error = f"{type(exc).__name__}: {exc}"[:200]
                    continue
                open_markets.add(row["market"])
                self.opened += 1
                opened.append({"market": row["market"], "quote": quote,
                               "amount_eur": ticket_eur, **result})
            if opened:
                self.last_entry = now
            snapshot = self.account.snapshot(marks)
        return {
            "ts": now, "paper_only": True, "order_permission": False,
            "opened": opened, "closed": closed,
            "positions": len(snapshot["positions"]),
            "equity_eur": round(snapshot["equity_eur"], 4),
            "cash_by_quote": snapshot["cash_by_quote"],
            "unpriced": snapshot["unpriced"][:20],
            "last_error": self.last_error,
        }

    def snapshot(self, prices=None):
        return self.account.snapshot({k: v["price"] for k, v in self.watch.items()
                                      if _price(v.get("price")) is not None} | (prices or {}))
