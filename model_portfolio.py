"""Conservative long-only paper accounting for next-bar research."""
from dataclasses import dataclass
from decimal import Decimal

from model_features import BUY, HOLD, SELL


@dataclass(frozen=True)
class Risk:
    fee_bps: int = 10
    slippage_bps: int = 10
    max_position: float = 0.50
    close_stop: float = 0.06
    drawdown_limit: float = 0.12


class Portfolio:
    def __init__(self, rules, risk, initial=25):
        self.risk = risk
        self.initial = self.cash = Decimal(str(initial))
        self.wins = self.losses = 0
        self.quantity = Decimal(0)
        self.step = Decimal(rules["step"])
        self.min_base = Decimal(rules["min_base"])
        self.min_quote = Decimal(rules["min_quote"])
        # A zero minimum disables the exchange filter, which lets the walk-forward
        # engine reuse this accounting without inventing a second one.
        if (not self.step.is_finite() or self.step <= 0
                or any(not value.is_finite() or value < 0 for value in (self.min_base, self.min_quote))):
            raise ValueError("Ungültige Börsen-Mindestwerte")
        fee = Decimal(risk.fee_bps) / 10_000
        slip = Decimal(risk.slippage_bps) / 10_000
        self.buy_factor = (1 + fee) * (1 + slip)
        self.sell_factor = (1 - fee) * (1 - slip)
        self.sell_slippage = 1 - slip
        self.peak = self.initial
        self.drawdown = 0.0
        self.entry = None
        self.close_requested = False
        self.locked = False
        self.fills = self.cycles = self.rejected = 0

    def equity(self, price):
        return self.cash + self.quantity * Decimal(str(price)) * self.sell_factor

    def _allowed(self, size, price):
        return size >= self.min_base and size * price >= self.min_quote

    def execute(self, requested, price):
        price = Decimal(str(price))
        action = SELL if self.close_requested or self.locked else requested
        if action == BUY and not self.quantity:
            budget = min(self.cash, self.equity(price) * Decimal(str(self.risk.max_position)))
            unit = price * self.buy_factor
            size = (budget / unit // self.step) * self.step
            if not self._allowed(size, price):
                self.rejected += 1
                return HOLD
            self.cash -= size * unit
            self.quantity = size
            self.entry = price
            self.fills += 1
            return BUY
        if action == SELL and self.quantity:
            if not self._allowed(self.quantity, price * self.sell_slippage):
                self.rejected += 1
                return HOLD
            proceeds = self.equity(price)
            entry_cost = self.quantity * self.entry * self.buy_factor
            net = proceeds - self.cash - entry_cost
            if net > 0:
                self.wins += 1
            elif net < 0:
                self.losses += 1
            self.cash = proceeds
            self.quantity = Decimal(0)
            self.entry = None
            self.close_requested = False
            self.fills += 1
            self.cycles += 1
            return SELL
        return HOLD

    def observe(self, close):
        equity = self.equity(close)
        self.peak = max(self.peak, equity)
        self.drawdown = max(self.drawdown, float(1 - equity / self.peak))
        if self.drawdown >= self.risk.drawdown_limit:
            self.locked = True
        if self.entry and Decimal(str(close)) / self.entry <= 1 - Decimal(str(self.risk.close_stop)):
            self.close_requested = True

    def summary(self, mark):
        equity = self.equity(mark)
        return {
            "ending_eur": round(float(equity), 8),
            "return_pct": round(float(equity / self.initial - 1) * 100, 6),
            "max_drawdown_pct": round(self.drawdown * 100, 6),
            "fills": self.fills, "round_trips": self.cycles, "wins": self.wins, "losses": self.losses,
            "min_size_rejected": self.rejected,
            "drawdown_locked": self.locked, "open_position": bool(self.quantity),
            "terminal_minimum_met": not self.quantity or self._allowed(
                self.quantity, Decimal(str(mark)) * self.sell_slippage),
        }


def replay(bars, actions, first_execution, last_execution, rules, risk, *, passive=False, initial=25, equity=None):
    portfolio = Portfolio(rules, risk, initial=initial)
    for i in range(first_execution, last_execution + 1):
        action = actions.get(i, HOLD)
        portfolio.execute(action, bars[i].open)
        if passive:
            current = portfolio.equity(bars[i].close)
            portfolio.peak = max(portfolio.peak, current)
            portfolio.drawdown = max(portfolio.drawdown, float(1 - current / portfolio.peak))
        else:
            portfolio.observe(bars[i].close)
        if equity is not None:
            equity.append(float(portfolio.equity(bars[i].close)))
    return portfolio.summary(bars[last_execution].close)
