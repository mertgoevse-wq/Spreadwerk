"""One-click paper trading: local coordinator plus live paper tickets.

The service owns the multi-quote paper account. It reads the live best bid/ask
that the dashboard already receives, opens small tickets, takes profit or stops
out, and keeps the local Ollama coordinator as an advisory planner. It cannot
place an exchange order and never leaves ``PAPER_ONLY``.
"""
from __future__ import annotations

import sqlite3
import threading
from collections import deque
from math import isfinite
from pathlib import Path
from time import time

import local_ai
from market import MAX_AGE_SECONDS
from microtrade import MicroConfig, MicroTrader
from multi_quote_live import LiveMultiQuote, is_cash_like
from multi_quote_paper import QUOTES, MultiQuotePaper

DEFAULT_BUDGET_EUR = 100.0
DEFAULT_INTERVAL = 20.0
MAX_TICKETS = 20
KILL_DRAWDOWN = 0.15
EQUITY_HISTORY_SECONDS = 86_400
EQUITY_HISTORY_INTERVAL = 30.0


def _policy_limits(data_dir):
    """Read the trade caps from the pre-registration, if one exists."""
    try:
        from preregistration import load_registration

        registration = load_registration(data_dir)
        document = (registration or {}).get("document") or {}
        run = document.get("run") or {}
        stop = document.get("stop_rules") or {}
        limits = {"max_trades": int(run.get("max_closed_trades") or 0),
                  "consecutive_losses": int(stop.get("consecutive_losses") or 0)}
    except (OSError, ValueError, TypeError, ImportError):
        return None
    return limits if any(limits.values()) else None


def prices_from_quotes(quotes):
    """Map ``venue:symbol`` to its mid price; only two-sided quotes count."""
    return {market: (bid + ask) / 2 for market, (bid, ask) in sides_from_quotes(quotes).items()}


def sides_from_quotes(quotes, *, now=None):
    prices = {}
    for quote in quotes or ():
        if not isinstance(quote, dict):
            continue
        venue, symbol = quote.get("venue"), quote.get("symbol")
        bid, ask = quote.get("bid"), quote.get("ask")
        if not (isinstance(venue, str) and isinstance(symbol, str)):
            continue
        if not (type(bid) in (int, float) and type(ask) in (int, float)
                and isfinite(ask) and 0 < bid <= ask):
            continue
        if now is not None:
            received = quote.get("ts")
            if type(received) not in (int, float) or not 0 <= now - received <= MAX_AGE_SECONDS:
                continue
        prices[f"{venue}:{symbol}"] = (float(bid), float(ask))
    return prices


def quote_of(symbol):
    """Quote currency of a live symbol.

    The live feed publishes bare base symbols (``BTC``) for EUR pairs, so an
    unsuffixed symbol is EUR. An explicit ``BTCUSDT`` keeps its own quote.
    """
    if not isinstance(symbol, str) or not symbol:
        return None
    for quote in QUOTES:
        if symbol.endswith(quote) and len(symbol) > len(quote):
            return quote
    return "EUR"


def split_market(market):
    venue, _, symbol = market.partition(":")
    return venue, symbol


class PaperLive:
    def __init__(self, data_dir, *, budget_eur=DEFAULT_BUDGET_EUR, interval=DEFAULT_INTERVAL,
                 max_positions=50, max_share=0.02, coordinator=None, quotes=None,
                 microtrade=None):
        self.account = MultiQuotePaper(data_dir / "paper-multi-live.db", fee_bps=10)
        # Legacy ledgers predate the funding table; derive one audit row from
        # their own trades without changing a single balance or position.
        self.account.reconstruct_funding()
        self.engine = LiveMultiQuote(self.account, budget_eur=budget_eur,
                                     max_positions=max_positions, max_share=max_share,
                                     min_ticket=1.0)
        # The autonomous micro policy trades the same ledger. It is off unless
        # it is started explicitly (API, CLI or ``[microtrade] autostart``).
        micro_mapping = ({key: value for key, value in microtrade.items() if key != "autostart"}
                         if isinstance(microtrade, dict) else {})
        micro_config = MicroConfig.from_mapping(micro_mapping)
        self.microtrade = MicroTrader(self.account, config=micro_config,
                                      state_path=Path(data_dir) / "microtrade-state.json",
                                      policy_limits=_policy_limits(data_dir))
        self.interval = max(5.0, float(interval))
        self.coordinator = coordinator or local_ai.LocalCoordinator()
        self._lock = threading.RLock()
        self._stop = None
        self._thread = None
        self._quotes = quotes or (lambda: ())
        self.started_at = None
        self.last_tick = None
        self.last_report = None
        self.tickets = []
        self.plan = None
        self.plan_error = None
        self.exposure_eur = self.engine.max_exposure_eur
        self.peak_equity = 0.0
        self.halted = False
        self.halt_reason = None
        self.equity_history = deque(maxlen=2_880)
        self._last_equity_record = 0.0

    @property
    def running(self):
        return self._stop is not None and not self._stop.is_set()

    def start(self, quotes):
        """Start ticking. ``quotes`` returns the dashboard's current quote list."""
        with self._lock:
            if self.running:
                return self.snapshot()
            self.engine.fund(self.engine.budget_eur)
            self.halted, self.halt_reason, self.peak_equity = False, None, 0.0
            self.exposure_eur = self.engine.max_exposure_eur
            self.started_at = time()
            self._quotes = quotes
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._tick_loop, name="paper-live", daemon=True)
            self._thread.start()
            threading.Thread(target=self._coordinate, name="paper-live-planner", daemon=True).start()
        return self.snapshot()

    def stop(self):
        with self._lock:
            stop, self._stop = self._stop, None
            thread, self._thread = self._thread, None
        self.microtrade.stop()
        if stop is not None:
            stop.set()
        if thread is not None:
            thread.join(timeout=5)
        return self.snapshot()

    def _tick_loop(self):
        stop = self._stop
        while not stop.wait(0.5):
            if self.last_tick is None or time() - self.last_tick >= self.interval:
                try:
                    self.tick()
                except (ValueError, OSError, sqlite3.Error):
                    self.last_report = {"error": "Papier-Tick fehlgeschlagen.", "ts": time()}

    def tick(self, quotes=None):
        now = time()
        sides = sides_from_quotes(self._quotes() if quotes is None else quotes,
                                 now=now if quotes is None else None)
        prices = {market: bid for market, (bid, _) in sides.items()}
        self.last_tick = now
        if not prices:
            return self.last_report
        # Fresh ledger, or fully wiped: funding is recorded once and never re-applied.
        self.engine.fund(self.engine.budget_eur)
        if self.microtrade.active:
            report = self.microtrade.step(sides, now)
            with self._lock:
                self.last_report = report
                for ticket in report.get("opened") or ():
                    self.tickets.append({**ticket, "ts": report["ts"]})
                for ticket in report.get("closed") or ():
                    self.tickets.append({"side": "SELL", **ticket})
                del self.tickets[:-MAX_TICKETS]
            return report
        if not self.halted:
            self.engine.max_exposure_eur = self.engine.capital_eur() * self.engine.exposure_share
        for market, (bid, ask) in sides.items():
            _, symbol = split_market(market)
            quote = quote_of(symbol)
            if quote is not None:
                self.engine.watch_market(market, quote, symbol, bid, score=ask / (ask - bid) if ask > bid else 1e8)
        report = self.engine.tick(prices, now, asks={market: ask for market, (_, ask) in sides.items()})
        # Guard on the full valuation, not just the markets priced this tick.
        self._guard(self.engine.snapshot(prices)["equity_eur"])
        with self._lock:
            self.last_report = report
            for ticket in report["opened"]:
                self.tickets.append({"side": "BUY", "ts": report["ts"], **ticket})
            for ticket in report["closed"]:
                self.tickets.append({"side": "SELL", "ts": report["ts"], **ticket})
            del self.tickets[:-MAX_TICKETS]
        return report

    def close_cash_like(self):
        """Sell inherited stablecoin positions at a fresh bid as normal trades.

        This is an exit, not a history rewrite: deposits, trades and every other
        position stay untouched. A stablecoin without a fresh two-sided quote is
        skipped instead of being sold at an invented price.
        """
        with self._lock:
            now = time()
            prices = {market: bid for market, (bid, _) in
                      sides_from_quotes(self._quotes(), now=now).items()}
            closed, skipped = [], []
            for row in self.account.position_rows():
                market = row["market"]
                if not is_cash_like(row["symbol"]):
                    continue
                price = prices.get(market)
                if price is None:
                    skipped.append(market)
                    continue
                try:
                    result = self.account.sell(market, price)
                except ValueError as exc:
                    self.last_error = f"{type(exc).__name__}: {exc}"[:200]
                    skipped.append(market)
                    continue
                closed.append({"side": "SELL", "ts": now, "market": market,
                               "reason": "cash_like_cleanup", **result})
            self.tickets.extend(closed)
            del self.tickets[:-MAX_TICKETS]
            self.last_report = {"closed_cash_like": len(closed),
                                "skipped": len(skipped), "ts": now}
        return {"closed": closed, "skipped": skipped, "snapshot": self.snapshot()}

    def flatten_all(self, *, reason="policy_transition"):
        """Sell every open position at a fresh bid as a normal paper trade.

        Used once, before a registered policy starts from a clean book.  It is
        an exit, not a history rewrite: the trades stay in the ledger and a
        position without a fresh quote is skipped instead of being sold at an
        invented price.  Callers must stop the micro policy first, because its
        own book would otherwise point at positions that no longer exist.
        """
        with self._lock:
            now = time()
            prices = {market: bid for market, (bid, _) in
                      sides_from_quotes(self._quotes(), now=now).items()}
            closed, skipped = [], []
            for row in self.account.position_rows():
                market = row["market"]
                price = prices.get(market)
                if price is None:
                    skipped.append({"market": market, "reason": "kein frischer Kurs"})
                    continue
                try:
                    result = self.account.sell(market, price)
                except ValueError as exc:
                    self.last_error = f"{type(exc).__name__}: {exc}"[:200]
                    skipped.append({"market": market, "reason": str(exc)[:120]})
                    continue
                closed.append({"side": "SELL", "ts": now, "market": market,
                               "reason": reason, **result})
            self.tickets.extend(closed)
            del self.tickets[:-MAX_TICKETS]
            self.last_report = {"closed_flatten": len(closed),
                                "skipped": len(skipped), "ts": now}
        return {"closed": closed, "skipped": skipped, "snapshot": self.snapshot()}

    def start_microtrade(self, quotes=None):
        """Start the loop and the autonomous micro policy on the same ledger."""
        self.microtrade.start()
        if not self.running:
            self.start(quotes if quotes is not None else self._quotes)
        return self.snapshot()

    def stop_microtrade(self):
        """Stop the policy and the loop: a stopped policy must not hand the
        ledger back to the legacy ticket loop without the user knowing."""
        self.microtrade.stop()
        self.stop()
        return self.snapshot()

    def kill_microtrade(self, reason="Manueller Notaus"):
        return self.microtrade.kill(reason)

    def reset_microtrade(self, confirm):
        return self.microtrade.reset(confirm)

    def _guard(self, equity):
        """Stop opening tickets after a deep drawdown; exits keep running."""
        self.peak_equity = max(self.peak_equity, float(equity))
        if self.peak_equity <= 0:
            return 0.0
        drawdown = 1 - float(equity) / self.peak_equity
        if drawdown >= KILL_DRAWDOWN and not self.halted:
            self.halted = True
            self.halt_reason = f"Drawdown {drawdown:.1%} >= {KILL_DRAWDOWN:.0%}"
            self.engine.max_exposure_eur = 0.0
        return drawdown

    def _coordinate(self):
        """Warm up Ollama and ask for one advisory plan; never blocks a tick."""
        try:
            if not local_ai.ensure_running(wait_seconds=20):
                self.plan_error = "Ollama ist nicht erreichbar."
                return
            self.plan = self.coordinator.plan({
                "mode": "PAPER_ONLY",
                "account": {"equity_eur": self.snapshot()["equity_eur"],
                            "budget_eur": self.engine.budget_eur},
                "task": "Ordne die naechsten Paper-Experimente und benenne das Hauptrisiko.",
            })
            self.plan_error = None
        except (local_ai.LocalAIError, ValueError) as exc:
            self.plan_error = f"{type(exc).__name__}: {exc}"[:200]

    def snapshot(self):
        # Mark the inventory even while stopped; remembered prices are flagged
        # as stale so a valuation is never presented as fresh when it is not.
        sides = sides_from_quotes(self._quotes(), now=time())
        fresh = {market: bid for market, (bid, _) in sides.items()}
        account = self.engine.snapshot(fresh)
        stale = [position["market"] for position in account["positions"]
                 if position["market"] not in fresh]
        coordinator = self.plan or ({"error": self.plan_error} if self.plan_error else None)
        start_capital = round(self.account.deposited_eur(), 4)
        # Positions without any mark are valued at their cost basis so the
        # headline equity cannot collapse just because a quote is missing.
        unpriced_cost = round(account["unpriced_cost_eur"], 4)
        equity_priced = round(account["equity_eur"], 4)
        equity = round(equity_priced + unpriced_cost, 4)
        now = time()
        with self._lock:
            cutoff = now - EQUITY_HISTORY_SECONDS
            while self.equity_history and self.equity_history[0]["ts"] < cutoff:
                self.equity_history.popleft()
            last = self.equity_history[-1] if self.equity_history else None
            if (last is None or now - self._last_equity_record >= EQUITY_HISTORY_INTERVAL
                    or abs(equity - last["equity_eur"]) >= 0.01):
                self.equity_history.append({"ts": now, "equity_eur": equity})
                self._last_equity_record = now
            history = list(self.equity_history)
        return {
            "running": self.running,
            "paper_only": True,
            "order_permission": False,
            # The configured target is a default for a new ledger, not a balance.
            "budget_eur": self.engine.budget_eur,
            "configured_capital_eur": round(self.engine.budget_eur, 4),
            "start_capital_eur": start_capital,
            "start_capital_source": self.account.funding_source(),
            "capital_mismatch_eur": round(self.engine.budget_eur - start_capital, 4),
            "cash_eur": round(account["cash_eur"], 4),
            "reserved_cash_eur": 0.0,
            "positions_eur": round(account["positions_eur"], 4),
            "unpriced_cost_eur": unpriced_cost,
            "equity_eur": equity,
            "equity_priced_eur": equity_priced,
            "pnl_eur": round(equity - start_capital, 4) if start_capital else None,
            "valuation_complete": account["unpriced_count"] == 0 and not stale,
            "unpriced_count": account["unpriced_count"] + len(stale),
            "stale_marks": stale[:50],
            "interval_s": self.interval,
            "started_at": self.started_at,
            "last_tick": self.last_tick,
            "opened_total": self.engine.opened,
            "closed_total": self.engine.closed,
            "halted": self.halted,
            "halt_reason": self.halt_reason,
            "drawdown_pct": round(max(0.0, 1 - account["equity_eur"] / self.peak_equity) * 100, 2)
            if self.peak_equity else 0.0,
            "positions": account["positions"][:50],
            "unpriced": account["unpriced"][:50],
            "position_count": self.account.position_count(),
            "cash_like_count": sum(1 for row in self.account.position_rows()
                                    if is_cash_like(row["symbol"])),
            "cash_by_quote": account["cash_by_quote"],
            "funding": self.account.funding_rows(),
            "tickets": self.tickets[-MAX_TICKETS:],
            "trades": account["trades"][:30],
            "history": history,
            "coordinator": coordinator,
            "mode": "MICROTRADE" if self.microtrade.active else "TICKETS",
            "microtrade": self.microtrade.snapshot(sides),
            "last_error": self.engine.last_error or self.microtrade.last_error,
        }
