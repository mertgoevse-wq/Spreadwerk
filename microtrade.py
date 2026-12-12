"""Autonomous microtrading on the internal paper ledger.

The engine trades the existing ``MultiQuotePaper`` account with very small
tickets. It reads only the quotes that are already in memory, uses a causal
short-window z-score (the newest tick is the only one that can create or close
a position), and enforces hard risk rails before any order:

* daily loss limit (per UTC day),
* kill drawdown from the peak equity (latched until a manual reset),
* maximum open positions, per-symbol limit and exposure cap,
* maximum entries per hour and per day,
* minimum time between entries and a cooldown after a stop,
* fresh two-sided quotes and a maximum spread.

Nothing here can reach an exchange. ``order_permission`` is always ``False``
and ``paper_only`` is always ``True``. A backtest or a paper fill is never
evidence of a live edge; the module only automates the internal ledger.
"""
from __future__ import annotations

import json
import math
import sqlite3
import threading
from collections import deque
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean, pstdev
from time import time

from multi_quote_live import is_cash_like
from multi_quote_paper import QUOTES

CONFIRM_RESET = "MIKRO-NEUSTART"
STATE_VERSION = 1
JOURNAL_LIMIT = 200
ENTRY_TIME_LIMIT = 500


def _finite(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _bounded(name, value, low, high, *, digits=4):
    if not _finite(value) or not low <= float(value) <= high:
        raise ValueError(f"{name} muss zwischen {low} und {high} liegen.")
    return round(float(value), digits)


@dataclass(frozen=True)
class MicroConfig:
    """Small tickets, tight limits, and no room for a runaway loop."""

    quote: str = "EUR"
    ticket_share: float = 0.02
    min_ticket_eur: float = 1.0
    max_ticket_eur: float = 25.0
    max_positions: int = 25
    max_per_symbol: int = 1
    max_exposure_share: float = 0.60
    window: int = 20
    min_samples: int = 12
    entry_z: float = 1.5
    exit_z: float = 0.25
    take_profit_bps: float = 120.0
    stop_bps: float = 90.0
    max_hold_seconds: float = 900.0
    max_spread_bps: float = 40.0
    min_seconds_between_entries: float = 15.0
    cooldown_after_stop_seconds: float = 60.0
    max_entries_per_hour: int = 60
    max_entries_per_day: int = 400
    daily_loss_limit_pct: float = 3.0
    kill_drawdown_pct: float = 10.0
    roundtrip_cost_bps: float = 20.0

    def __post_init__(self):
        if self.quote not in QUOTES:
            raise ValueError(f"Quote muss eine von {', '.join(QUOTES)} sein.")
        object.__setattr__(self, "ticket_share",
                           _bounded("Ticket-Anteil", self.ticket_share, 0.001, 0.20, digits=5))
        object.__setattr__(self, "min_ticket_eur",
                           _bounded("Mindestticket", self.min_ticket_eur, 0.5, 1_000.0, digits=2))
        object.__setattr__(self, "max_ticket_eur",
                           _bounded("Höchstticket", self.max_ticket_eur, 1.0, 10_000.0, digits=2))
        if self.max_ticket_eur < self.min_ticket_eur:
            raise ValueError("Höchstticket muss mindestens so groß wie das Mindestticket sein.")
        for name, low, high in (
            ("max_positions", 1, 100),
            ("max_per_symbol", 1, 20),
            ("window", 10, 240),
            ("min_samples", 5, 240),
            ("max_entries_per_hour", 1, 600),
            ("max_entries_per_day", 1, 5_000),
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise ValueError(f"{name} muss eine ganze Zahl zwischen {low} und {high} sein.")
        if self.min_samples > self.window:
            raise ValueError("min_samples darf nicht größer als das Fenster sein.")
        object.__setattr__(self, "max_exposure_share",
                           _bounded("Exposure-Anteil", self.max_exposure_share, 0.05, 0.95))
        object.__setattr__(self, "entry_z", _bounded("Einstiegsschwelle", self.entry_z, 0.5, 5.0))
        object.__setattr__(self, "exit_z", _bounded("Ausstiegsschwelle", self.exit_z, -1.0, 5.0))
        object.__setattr__(self, "take_profit_bps",
                           _bounded("Take-Profit (bp)", self.take_profit_bps, 10.0, 5_000.0, digits=1))
        object.__setattr__(self, "stop_bps",
                           _bounded("Stop (bp)", self.stop_bps, 10.0, 2_000.0, digits=1))
        object.__setattr__(self, "max_hold_seconds",
                           _bounded("Haltezeit", self.max_hold_seconds, 30.0, 86_400.0, digits=0))
        object.__setattr__(self, "max_spread_bps",
                           _bounded("Maximalspread (bp)", self.max_spread_bps, 1.0, 500.0, digits=1))
        object.__setattr__(self, "min_seconds_between_entries",
                           _bounded("Mindestabstand", self.min_seconds_between_entries, 0.0, 3_600.0, digits=1))
        object.__setattr__(self, "cooldown_after_stop_seconds",
                           _bounded("Cooldown nach Stop", self.cooldown_after_stop_seconds, 0.0, 86_400.0, digits=0))
        object.__setattr__(self, "daily_loss_limit_pct",
                           _bounded("Tagesverlustgrenze", self.daily_loss_limit_pct, 0.1, 20.0, digits=2))
        object.__setattr__(self, "kill_drawdown_pct",
                           _bounded("Kill-Drawdown", self.kill_drawdown_pct, 1.0, 50.0, digits=2))
        object.__setattr__(self, "roundtrip_cost_bps",
                           _bounded("Rundlaufkosten", self.roundtrip_cost_bps, 0.0, 1_000.0, digits=1))

    def view(self):
        return asdict(self)

    @classmethod
    def from_mapping(cls, mapping):
        """Build a config from ``[microtrade]``; unknown keys are rejected."""
        if not isinstance(mapping, dict):
            return cls()
        allowed = {field for field in cls.__dataclass_fields__}
        unknown = set(mapping) - allowed
        if unknown:
            raise ValueError(f"Unbekannte Mikrohandel-Felder: {', '.join(sorted(unknown))}")
        return cls(**mapping)


def _quote_of(market):
    """Quote currency of a ``venue:SYMBOL`` key, or ``None``."""
    _, _, symbol = str(market).partition(":")
    if not symbol:
        return None
    for quote in QUOTES:
        if symbol.endswith(quote) and len(symbol) > len(quote):
            return quote
    return "EUR"


class MicroTrader:
    """Stateful micro policy for the shared paper account."""

    def __init__(self, account, *, config=None, state_path=None, clock=time,
                 policy_limits=None):
        self.account = account
        self.config = config if isinstance(config, MicroConfig) else MicroConfig(**(config or {}))
        self.state_path = Path(state_path) if state_path else None
        self.clock = clock
        # Limits come from the pre-registration document, never from a guess.
        # Without a registration (unit tests, ad-hoc runs) the engine has none.
        self.policy_limits = dict(policy_limits or {})
        self.lock = threading.RLock()
        self.active = False
        self.started_at = None
        self.last_tick = None
        self.halted = False
        self.halt_reason = None
        self.entries_blocked = None
        self.peak_equity = 0.0
        self.day_key = None
        self.day_start_equity = None
        self.day_entries = 0
        self.last_entry = 0.0
        self.cooldown_until = 0.0
        self.realized_eur = 0.0
        self.fees_eur = 0.0
        self.counts = {"entries": 0, "exits": 0, "wins": 0, "losses": 0}
        self.series = {}
        self.last_bids = {}
        self.open = {}
        self.journal = deque(maxlen=JOURNAL_LIMIT)
        self.entry_times = deque(maxlen=ENTRY_TIME_LIMIT)
        self.last_error = None
        self._flatten = False
        self._load_state()

    # ------------------------------------------------------------------ state
    @property
    def running(self):
        return bool(self.active)

    def start(self, now=None):
        with self.lock:
            self.active = True
            self.started_at = self.started_at or float(now if now is not None else self.clock())
            self.last_error = None
            self._save_state()
            return self.snapshot()

    def stop(self):
        with self.lock:
            self.active = False
            self._save_state()
            return self.snapshot()

    def kill(self, reason="Manueller Notaus"):
        with self.lock:
            self.halted = True
            self.halt_reason = str(reason)[:200]
            self.entries_blocked = self.halt_reason
            self._flatten = True
            self._save_state()
            return self.snapshot()

    def reset(self, confirm):
        """Re-arm after a kill. Deliberately needs the exact phrase."""
        if confirm != CONFIRM_RESET:
            raise ValueError(f"Exakte Bestätigung '{CONFIRM_RESET}' erforderlich.")
        with self.lock:
            self.halted = False
            self.halt_reason = None
            self.entries_blocked = None
            self._flatten = False
            equity = self._equity({})
            self.peak_equity = float(equity or 0.0)
            self.day_key = None
            self.day_start_equity = None
            self.day_entries = 0
            self._save_state()
            return self.snapshot()

    def _load_state(self):
        if self.state_path is None or not self.state_path.is_file():
            return
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(payload, dict) or payload.get("version") != STATE_VERSION:
            return
        self.peak_equity = float(payload.get("peak_equity_eur") or 0.0)
        self.halted = payload.get("halted") is True
        self.halt_reason = payload.get("halt_reason") if isinstance(payload.get("halt_reason"), str) else None
        self.day_key = payload.get("day_key") if isinstance(payload.get("day_key"), str) else None
        self.day_start_equity = payload.get("day_start_equity_eur")
        self.day_entries = int(payload.get("day_entries") or 0)
        self.last_entry = float(payload.get("last_entry_ts") or 0.0)
        self.cooldown_until = float(payload.get("cooldown_until_ts") or 0.0)
        self.realized_eur = float(payload.get("realized_eur") or 0.0)
        self.fees_eur = float(payload.get("fees_eur") or 0.0)
        counts = payload.get("counts")
        if isinstance(counts, dict):
            for key in self.counts:
                value = counts.get(key)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    self.counts[key] = value
        open_rows = payload.get("open")
        if isinstance(open_rows, dict):
            for market, row in open_rows.items():
                if isinstance(row, dict) and _finite(row.get("entry_price")):
                    self.open[str(market)] = {
                        "market": str(market),
                        "symbol": str(row.get("symbol") or str(market).partition(":")[2]),
                        "entry_price": float(row["entry_price"]),
                        "entry_ts": float(row.get("entry_ts") or 0.0),
                        "amount_eur": float(row.get("amount_eur") or 0.0),
                        "quantity": float(row.get("quantity") or 0.0),
                        "cost_quote": float(row.get("cost_quote") or 0.0),
                        "adopted": row.get("adopted") is True,
                        "entry_z": row.get("entry_z"),
                    }
        journal = payload.get("journal")
        if isinstance(journal, list):
            for row in journal[-JOURNAL_LIMIT:]:
                if isinstance(row, dict):
                    self.journal.append(row)
        times = payload.get("entry_times")
        if isinstance(times, list):
            for stamp in times[-ENTRY_TIME_LIMIT:]:
                if _finite(stamp):
                    self.entry_times.append(float(stamp))
        # A kill must flatten after a restart too, not only in the running process.
        self._flatten = self.halted

    def _save_state(self):
        if self.state_path is None:
            return
        payload = {
            "version": STATE_VERSION,
            "saved_at": self.clock(),
            "peak_equity_eur": round(self.peak_equity, 6),
            "halted": self.halted,
            "halt_reason": self.halt_reason,
            "day_key": self.day_key,
            "day_start_equity_eur": self.day_start_equity,
            "day_entries": self.day_entries,
            "last_entry_ts": self.last_entry,
            "cooldown_until_ts": self.cooldown_until,
            "realized_eur": round(self.realized_eur, 6),
            "fees_eur": round(self.fees_eur, 6),
            "counts": dict(self.counts),
            "open": self.open,
            "journal": list(self.journal)[-JOURNAL_LIMIT:],
            "entry_times": list(self.entry_times)[-ENTRY_TIME_LIMIT:],
        }
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False,
                                            indent=1), encoding="utf-8")
            temporary.replace(self.state_path)
        except (OSError, ValueError) as exc:
            self.last_error = f"Zustand nicht gespeichert: {type(exc).__name__}"[:200]

    # ---------------------------------------------------------------- signals
    def observe(self, sides, now):
        """Remember the mid of every two-sided quote; never look ahead."""
        for market, row in sides.items():
            bid, ask = row
            mid = (bid + ask) / 2
            self.last_bids[market] = float(bid)
            history = self.series.setdefault(market, deque(maxlen=self.config.window))
            if history and now - history[-1][0] <= 1e-9:
                history[-1] = (now, mid)
            else:
                history.append((now, mid))

    def zscore(self, market):
        history = self.series.get(market)
        if not history or len(history) < self.config.min_samples:
            return None
        values = [price for _, price in history]
        mean = fmean(values)
        deviation = pstdev(values)
        if deviation <= 0:
            return 0.0
        return (values[-1] - mean) / deviation

    # ------------------------------------------------------------------ engine
    def _clean_sides(self, sides):
        """Accept ``(bid, ask)`` pairs or a single mark for a read-only snapshot."""
        clean = {}
        for market, row in (sides or {}).items():
            if not isinstance(market, str):
                continue
            if isinstance(row, (tuple, list)) and len(row) == 2:
                bid, ask = row
            elif _finite(row):
                bid = ask = row
            else:
                continue
            if not (_finite(bid) and _finite(ask) and 0 < bid <= ask):
                continue
            clean[market] = (float(bid), float(ask))
        return clean

    def _marks(self, bids):
        # A quote can age out while a position is held. Mark with the last seen
        # bid instead of dropping the position, and value a never-seen position
        # at cost. Equity must not collapse when one quote is missing.
        marks = {**self.last_bids, **(bids or {})}
        try:
            snapshot = self.account.snapshot(marks)
        except (OSError, ValueError, sqlite3.Error):
            self.last_error = "Papierkonto nicht lesbar."
            return {"equity_eur": 0.0, "positions": [], "positions_eur": 0.0,
                    "unpriced": [], "unpriced_cost_eur": 0.0}
        cost = float(snapshot.get("unpriced_cost_eur") or 0.0)
        if cost:
            snapshot["equity_eur"] = float(snapshot.get("equity_eur") or 0.0) + cost
        return snapshot

    def _equity(self, bids):
        return self._marks(bids).get("equity_eur")

    def _adopt(self, positions, now, unpriced=()):
        """Adopt inventory from the legacy loop so a restart manages everything."""
        present = {row["market"]: row for row in positions}
        keep = set(present) | {str(market) for market in unpriced}
        for market, row in present.items():
            if market in self.open:
                continue
            entry = row.get("avg_price_quote")
            if not _finite(entry) or entry <= 0:
                continue
            self.open[market] = {
                "market": market,
                "symbol": row.get("symbol") or market.partition(":")[2],
                "entry_price": float(entry),
                "entry_ts": now,
                "amount_eur": float(row.get("value_eur") or 0.0),
                "quantity": float(row.get("quantity") or 0.0),
                "adopted": True,
                "entry_z": None,
            }
        for market in list(self.open):
            if market not in keep:
                self.open.pop(market, None)

    def _risk(self, equity, now):
        equity = float(equity or 0.0)
        if equity <= 0:
            return 0.0
        self.peak_equity = max(self.peak_equity, equity)
        day = datetime.fromtimestamp(now, tz=UTC).date().isoformat()
        if self.day_key != day:
            self.day_key = day
            self.day_start_equity = equity
            self.day_entries = 0
        drawdown = 0.0
        if self.peak_equity > 0:
            drawdown = max(0.0, (self.peak_equity - equity) / self.peak_equity * 100.0)
        if drawdown >= self.config.kill_drawdown_pct and not self.halted:
            self.halted = True
            self.halt_reason = (f"Kill-Drawdown {drawdown:.2f} % >= "
                                f"{self.config.kill_drawdown_pct:.2f} %")
            self.entries_blocked = self.halt_reason
            self._flatten = True
        if self.halted:
            self.entries_blocked = self.halt_reason
        elif self.day_start_equity:
            day_pnl = (equity / float(self.day_start_equity) - 1) * 100.0
            if day_pnl <= -self.config.daily_loss_limit_pct:
                self.entries_blocked = (f"Tagesverlust {day_pnl:.2f} % <= "
                                        f"-{self.config.daily_loss_limit_pct:.2f} %")
            else:
                self.entries_blocked = None
        return drawdown

    def _exits(self, sides, now):
        closed = []
        for market, position in list(self.open.items()):
            row = sides.get(market)
            if row is None:
                continue
            bid, _ = row
            entry = position.get("entry_price")
            if not _finite(entry) or entry <= 0:
                continue
            gross_bps = (bid / entry - 1) * 10_000
            age = max(0.0, now - float(position.get("entry_ts") or now))
            z = self.zscore(market)
            reason = None
            if self._flatten:
                reason = "kill_flatten"
            elif gross_bps >= self.config.take_profit_bps:
                reason = "take_profit"
            elif gross_bps <= -self.config.stop_bps:
                reason = "stop"
            elif age >= self.config.max_hold_seconds:
                reason = "time_stop"
            elif z is not None and z >= self.config.exit_z:
                reason = "mean_reverted"
            if reason is None:
                continue
            try:
                result = self.account.sell(market, bid)
            except (ValueError, OSError, sqlite3.Error) as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"[:200]
                continue
            quantity = float(result.get("quantity") or 0.0)
            cost = position.get("cost_quote")
            if not _finite(cost) or float(cost) <= 0:
                # Adopted inventory has no recorded purchase; use the entry notional.
                cost = quantity * float(entry)
            pnl_quote = float(result.get("proceeds_quote") or 0.0) - float(cost)
            rate = self.account.fx.get(result.get("quote") or self.config.quote, 1.0)
            pnl_eur = pnl_quote * rate
            self.realized_eur += pnl_eur
            self.fees_eur += float(result.get("fee_quote") or 0.0) * rate
            won = pnl_eur > 0
            self.counts["exits"] += 1
            self.counts["wins" if won else "losses"] += 1
            if reason == "stop":
                self.cooldown_until = max(self.cooldown_until,
                                          now + self.config.cooldown_after_stop_seconds)
            row = {
                "ts": now,
                "market": market,
                "symbol": position.get("symbol"),
                "reason": reason,
                "gross_bps": round(gross_bps, 2),
                "net_bps_estimate": round(gross_bps - self.config.roundtrip_cost_bps, 2),
                "hold_seconds": round(age, 1),
                "pnl_eur": round(pnl_eur, 6),
                "won": won,
                "adopted": bool(position.get("adopted")),
            }
            self.journal.append(row)
            self.open.pop(market, None)
            closed.append({**row, "paper_only": True})
        if not self.open and self._flatten:
            self._flatten = False
        return closed

    def _policy_abort(self):
        """Stop the registered run at its own written-down limits.

        Only counts positions the policy opened; inherited 1-EUR tickets are
        closed but never end the run.  Returns the reason, or ``None``.
        """
        maximum = self.policy_limits.get("max_trades")
        consecutive = self.policy_limits.get("consecutive_losses")
        rows = [row for row in self.journal if not row.get("adopted")]
        if isinstance(maximum, int) and maximum > 0 and len(rows) >= maximum:
            return f"{maximum} Politik-Trades erreicht"
        if isinstance(consecutive, int) and consecutive > 0 and len(rows) >= consecutive:
            tail = rows[-consecutive:]
            if all(not row.get("won") for row in tail):
                return f"{consecutive} Verluste in Folge"
        return None

    def _ticket(self, equity):
        raw = max(0.0, float(equity or 0.0)) * self.config.ticket_share
        ticket = min(self.config.max_ticket_eur, max(self.config.min_ticket_eur, raw))
        return math.floor(ticket * 100) / 100

    def _rate_ok(self, now):
        hour = [stamp for stamp in self.entry_times if now - stamp < 3_600]
        day = [stamp for stamp in self.entry_times
               if self.day_key and datetime.fromtimestamp(stamp, tz=UTC).date().isoformat() == self.day_key]
        if len(hour) >= self.config.max_entries_per_hour:
            return False, "Stundengrenze erreicht"
        if len(day) >= self.config.max_entries_per_day:
            return False, "Tagesgrenze erreicht"
        return True, None

    def _entries(self, sides, equity, now):
        if self.halted or self.entries_blocked or self._flatten:
            return []
        if len(self.open) >= self.config.max_positions:
            self.entries_blocked = "Maximale Positionszahl erreicht"
            return []
        if now < self.cooldown_until:
            return []
        if now - self.last_entry < self.config.min_seconds_between_entries:
            return []
        allowed, why = self._rate_ok(now)
        if not allowed:
            self.entries_blocked = why
            return []
        by_symbol = {}
        for position in self.open.values():
            by_symbol[position.get("symbol")] = by_symbol.get(position.get("symbol"), 0) + 1
        candidates = []
        for market, (bid, ask) in sides.items():
            if market in self.open:
                continue
            if _quote_of(market) != self.config.quote:
                continue
            symbol = market.partition(":")[2]
            if not symbol or is_cash_like(symbol):
                continue
            z = self.zscore(market)
            if z is None or z > -self.config.entry_z:
                continue
            mid = (bid + ask) / 2
            spread_bps = (ask - bid) / mid * 10_000
            if spread_bps > self.config.max_spread_bps:
                continue
            candidates.append((z, spread_bps, market, symbol, ask))
        candidates.sort(key=lambda row: (row[0], row[2]))
        exposed = sum(float(row.get("amount_eur") or 0.0) for row in self.open.values())
        ceiling = max(0.0, float(equity or 0.0)) * self.config.max_exposure_share
        opened = []
        for z, spread_bps, market, symbol, ask in candidates:
            if len(self.open) >= self.config.max_positions:
                break
            if by_symbol.get(symbol, 0) >= self.config.max_per_symbol:
                continue
            if now - self.last_entry < self.config.min_seconds_between_entries:
                break
            allowed, why = self._rate_ok(now)
            if not allowed:
                self.entries_blocked = why
                break
            if exposed >= ceiling:
                self.entries_blocked = "Exposure-Grenze erreicht"
                break
            ticket = self._ticket(equity)
            available = float(self.account.balances().get(self.config.quote, 0.0))
            ticket = min(ticket, math.floor(max(0.0, available) * 100) / 100)
            if ticket < self.config.min_ticket_eur or exposed + ticket > ceiling:
                self.entries_blocked = "Kein freies Spielgeld für ein Mindestticket"
                break
            try:
                result = self.account.buy(market, self.config.quote, symbol, ticket, ask)
            except (ValueError, OSError, sqlite3.Error) as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"[:200]
                continue
            rate = self.account.fx.get(result.get("quote") or self.config.quote, 1.0)
            self.fees_eur += float(result.get("fee_quote") or 0.0) * rate
            self.open[market] = {
                "market": market,
                "symbol": symbol,
                "entry_price": float(ask),
                "entry_ts": now,
                "amount_eur": ticket,
                "quantity": float(result.get("quantity") or 0.0),
                "cost_quote": float(result.get("amount_quote") or 0.0),
                "adopted": False,
                "entry_z": round(z, 4),
            }
            by_symbol[symbol] = by_symbol.get(symbol, 0) + 1
            exposed += ticket
            self.counts["entries"] += 1
            self.day_entries += 1
            self.last_entry = now
            self.entry_times.append(now)
            opened.append({"side": "BUY", "ts": now, "market": market, "symbol": symbol,
                           "reason": "micro_dip", "z": round(z, 4),
                           "spread_bps": round(spread_bps, 2),
                           "amount_eur": ticket, "price_quote": float(ask),
                           "quantity": float(result.get("quantity") or 0.0),
                           "paper_only": True})
        return opened

    def step(self, sides, now=None):
        """One autonomous decision. Exits first, then at most the configured entries."""
        now = float(now if now is not None else self.clock())
        with self.lock:
            if not self.active:
                return {"ts": now, "paper_only": True, "order_permission": False,
                        "opened": [], "closed": [], "active": False}
            clean = self._clean_sides(sides)
            bids = {market: bid for market, (bid, _) in clean.items()}
            self.observe(clean, now)
            snapshot = self._marks(bids)
            equity = float(snapshot.get("equity_eur") or 0.0)
            self._adopt(snapshot.get("positions") or [], now,
                       snapshot.get("unpriced") or ())
            drawdown = self._risk(equity, now)
            closed = self._exits(clean, now)
            snapshot = self._marks(bids)
            equity = float(snapshot.get("equity_eur") or 0.0)
            opened = self._entries(clean, equity, now)
            abort = self._policy_abort()
            if abort and not self.halted:
                self.kill(abort)
            self.last_tick = now
            self._save_state()
            return {
                "ts": now,
                "paper_only": True,
                "order_permission": False,
                "active": True,
                "opened": opened,
                "closed": closed,
                "positions": len(self.open),
                "equity_eur": round(equity, 4),
                "drawdown_pct": round(drawdown, 2),
                "entries_blocked": self.entries_blocked,
                "halted": self.halted,
                "last_error": self.last_error,
            }

    # --------------------------------------------------------------- reporting
    def stats(self):
        rows = list(self.journal)
        trades = len(rows)
        wins = sum(1 for row in rows if row.get("won"))
        losses = trades - wins
        net = [float(row.get("net_bps_estimate") or 0.0) for row in rows]
        gross = [float(row.get("gross_bps") or 0.0) for row in rows]
        gains = sum(value for value in net if value > 0)
        pain = -sum(value for value in net if value < 0)
        # Positions inherited from the old 1-EUR loop belong to the account, not
        # to the registered policy.  They are closed and journaled, but they
        # must not enter the policy's own trade count or expectancy.
        policy = [row for row in rows if not row.get("adopted")]
        policy_net = [float(row.get("net_bps_estimate") or 0.0) for row in policy]
        return {
            "trades": trades,
            "policy_trades": len(policy),
            "inherited_trades": trades - len(policy),
            "policy_expectancy_bps": round(fmean(policy_net), 2) if policy_net else None,
            "wins": wins,
            "losses": losses,
            "win_rate": round(wins / trades, 4) if trades else None,
            "expectancy_bps": round(fmean(net), 2) if net else None,
            "avg_gross_bps": round(fmean(gross), 2) if gross else None,
            "best_bps": round(max(net), 2) if net else None,
            "worst_bps": round(min(net), 2) if net else None,
            "profit_factor": round(gains / pain, 3) if pain > 0 else None,
            "realized_eur": round(self.realized_eur, 4),
            "fees_eur": round(self.fees_eur, 4),
            "avg_hold_seconds": round(fmean([float(row.get("hold_seconds") or 0.0)
                                            for row in rows]), 1) if rows else None,
        }

    def snapshot(self, prices=None):
        # The HTTP thread reads while the tick thread writes; one lock keeps
        # both views consistent.
        with self.lock:
            return self._snapshot(prices)

    def _snapshot(self, prices=None):
        fresh = {market: bid for market, (bid, _) in self._clean_sides(prices or {}).items()}
        self.last_bids.update(fresh)
        bids = {**self.last_bids, **fresh}
        snapshot = self._marks(fresh)
        equity = float(snapshot.get("equity_eur") or 0.0)
        drawdown = (max(0.0, (self.peak_equity - equity) / self.peak_equity * 100.0)
                    if self.peak_equity > 0 else 0.0)
        day_pnl = None
        if self.day_start_equity:
            day_pnl = round((equity / float(self.day_start_equity) - 1) * 100.0, 3)
        positions = []
        for market, position in sorted(self.open.items()):
            price = bids.get(market)
            entry = float(position.get("entry_price") or 0.0)
            change = (price / entry - 1) * 10_000 if price and entry else None
            positions.append({
                "market": market,
                "symbol": position.get("symbol"),
                "entry_price": round(entry, 8),
                "price_quote": round(price, 8) if price else None,
                "change_bps": round(change, 2) if change is not None else None,
                "amount_eur": round(float(position.get("amount_eur") or 0.0), 4),
                "age_seconds": round(max(0.0, self.clock() - float(position.get("entry_ts") or 0.0)), 1),
                "price_stale": price is not None and market not in fresh,
                "adopted": bool(position.get("adopted")),
            })
        hour = sum(1 for stamp in self.entry_times if self.clock() - stamp < 3_600)
        marks = self._clean_sides(prices or {})
        signals = []
        for market, history in self.series.items():
            z = self.zscore(market)
            if z is None:
                continue
            row = marks.get(market)
            midpoint = (row[0] + row[1]) / 2 if row else None
            spread_bps = ((row[1] - row[0]) / midpoint * 10_000
                          if row and midpoint else None)
            signals.append({"market": market, "z": round(z, 3), "samples": len(history),
                            "spread_bps": round(spread_bps, 2) if spread_bps is not None else None})
        signals.sort(key=lambda row: row["z"])
        return {
            "mode": "PAPER_ONLY",
            "paper_only": True,
            "order_permission": False,
            "active": self.active,
            "autonomous": bool(self.active),
            "halted": self.halted,
            "halt_reason": self.halt_reason,
            "entries_blocked": self.entries_blocked,
            "started_at": self.started_at,
            "last_tick": self.last_tick,
            "heartbeat_age_s": round(max(0.0, self.clock() - self.last_tick), 1)
            if self.last_tick else None,
            "config": self.config.view(),
            "equity_eur": round(equity, 4),
            "peak_equity_eur": round(self.peak_equity, 4),
            "pnl_eur": round(equity - float(self.account.deposited_eur() or 0.0), 4)
            if self.account.deposited_eur() else None,
            "realized_eur": round(self.realized_eur, 4),
            "fees_eur": round(self.fees_eur, 4),
            "drawdown_pct": round(drawdown, 2),
            "day": {
                "key": self.day_key,
                "start_equity_eur": self.day_start_equity,
                "pnl_pct": day_pnl,
                "entries": self.day_entries,
                "loss_limit_pct": self.config.daily_loss_limit_pct,
            },
            "rates": {
                "entries_last_hour": hour,
                "max_entries_per_hour": self.config.max_entries_per_hour,
                "max_entries_per_day": self.config.max_entries_per_day,
                "last_entry": self.last_entry or None,
                "cooldown_until": self.cooldown_until or None,
            },
            "counts": {**self.counts, "open": len(self.open)},
            "limits": {
                "max_positions": self.config.max_positions,
                "max_exposure_eur": round(max(0.0, equity) * self.config.max_exposure_share, 2),
                "exposure_eur": round(sum(float(row.get("amount_eur") or 0.0)
                                          for row in self.open.values()), 2),
            },
            "stats": self.stats(),
            "signals": signals[:8],
            "signal_counts": {
                "tracked": len(self.series),
                "ready": sum(1 for row in signals if row["samples"] >= self.config.min_samples),
                "below_entry": sum(1 for row in signals if row["z"] <= -self.config.entry_z),
            },
            "positions": positions,
            "journal": list(self.journal)[-20:],
            "state_path": str(self.state_path) if self.state_path else None,
            "last_error": self.last_error,
            "note": ("Autonomer Mikrohandel auf dem internen Spielgeld-Ledger. "
                     "Keine Börsenorder, kein Echtgeld."),
        }
