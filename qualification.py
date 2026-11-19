"""An independent forward paper campaign for a frozen two-venue candidate."""
import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from arbitrage import MAX_SKEW, ONE, ZERO, PaperArbitrage


PLAN = {
    "version": 1,
    "symbol": "BTC",
    "buy": "Binance",
    "seed_venue": "Bitvavo",
    "fee_bps": {"Binance": 10, "Bitvavo": 25},
    "slippage_bps": 5,
    "min_net_bps": 10,
}


class Qualification:
    """Size and fill with the same paper engine, but with fresh, separate wallets."""

    def __init__(self, path: Path):
        self.path = path
        self.account = PaperArbitrage(
            path, PLAN["fee_bps"], seed_symbol=PLAN["symbol"], seed_venue=PLAN["seed_venue"],
            slippage_bps=PLAN["slippage_bps"], min_net_bps=PLAN["min_net_bps"],
        )
        self.stats = {
            "running": False, "started_at": None, "last_aligned_at": None,
            "aligned_frames": 0, "positive_frames": {}, "eligible_frames": {},
            "best_net_bps": {},
            "baseline_cash_eur": None, "seed_quantity": None,
        }
        self.previous = None
        self.aligned = False
        self.last_flush = 0
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS qualification "
                       "(id INTEGER PRIMARY KEY CHECK (id=1), plan TEXT, stats TEXT)")
            db.execute("INSERT OR IGNORE INTO qualification VALUES (1, ?, ?)",
                       (json.dumps(PLAN, sort_keys=True), json.dumps(self.stats)))
            plan, stats = db.execute("SELECT plan, stats FROM qualification WHERE id=1").fetchone()
        if json.loads(plan) != PLAN:
            raise ValueError("Der gespeicherte Paper-Kandidat verwendet ein anderes Regelwerk")
        self.stats.update(json.loads(stats))

    @property
    def running(self):
        return self.stats["running"]

    def set_running(self, value, now):
        updated = {**self.stats, "running": value}
        if value and updated["started_at"] is None:
            updated["started_at"] = now
        self._save(updated)
        self.stats = updated
        self.account.pending = None
        self.previous = None

    def flush(self):
        self._save(self.stats)

    def _save(self, stats):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE qualification SET stats=? WHERE id=1", (json.dumps(stats),))

    def _baseline(self):
        name = PLAN["seed_venue"]
        symbol = PLAN["symbol"]
        quote = self.account.quotes.get((name, symbol))
        qty = Decimal(self.stats["seed_quantity"] or "0")
        cash = self.stats["baseline_cash_eur"]
        if quote is None or not qty or quote.bid_size < qty or cash is None:
            return None
        valuation = qty * quote.bid * (ONE - self.account.slippage) * (ONE - self.account.fees[name])
        return float(Decimal(cash) + valuation)

    def _cycles(self):
        net = closed_net = ZERO
        position = ZERO
        count = 0
        with closing(sqlite3.connect(self.path)) as db:
            for (payload,) in db.execute("SELECT payload FROM paper_fills ORDER BY id"):
                trade = json.loads(payload)
                qty = Decimal(str(trade["quantity"]))
                position += qty if trade["buy"] == PLAN["buy"] else -qty
                net += Decimal(str(trade["net_eur"]))
                if position == ZERO:
                    count += 1
                    closed_net += net
                    net = ZERO
        return count, float(closed_net)

    def update(self, raw_quotes, now):
        if not self.running and self.stats["started_at"] is None:
            return
        quotes = [row for row in raw_quotes
                  if row["symbol"] == PLAN["symbol"] and row["venue"] in PLAN["fee_bps"]]
        self.account.update(quotes, now, running=self.running)
        first = self.account.quotes.get((PLAN["buy"], PLAN["symbol"]))
        second = self.account.quotes.get((PLAN["seed_venue"], PLAN["symbol"]))
        self.aligned = bool(first and second and abs(first.ts - second.ts) <= MAX_SKEW)
        if not self.running:
            return
        if self.account.seeded and self.stats["seed_quantity"] is None:
            qty = sum(row["assets"].get(PLAN["symbol"], ZERO) for row in self.account.balances.values())
            with closing(sqlite3.connect(self.path)) as db:
                realized = db.execute("SELECT COALESCE(SUM(net_eur), 0) FROM paper_fills").fetchone()[0]
            cash = sum(row["cash"] for row in self.account.balances.values()) - Decimal(str(realized))
            self.stats.update(seed_quantity=str(qty), baseline_cash_eur=str(cash))
            self.flush()
        if not self.aligned:
            return
        if self.previous and (first.ts <= self.previous[0] or second.ts <= self.previous[1]):
            return
        self.previous = first.ts, second.ts
        self.stats["last_aligned_at"] = now
        self.stats["aligned_frames"] += 1
        for row in self.account.opportunities:
            direction = row["buy"] + " → " + row["sell"]
            best = self.stats["best_net_bps"]
            best[direction] = max(best.get(direction, row["net_bps"]), row["net_bps"])
            if row["net_bps"] > 0:
                positive = self.stats["positive_frames"]
                positive[direction] = positive.get(direction, 0) + 1
            if row["eligible"]:
                eligible = self.stats["eligible_frames"]
                eligible[direction] = eligible.get(direction, 0) + 1
        if now - self.last_flush >= 15:
            self.flush()
            self.last_flush = now

    def snapshot(self):
        account = self.account.snapshot()
        cycles, cycle_net = self._cycles()
        baseline = self._baseline()
        equity = account["equity_eur"]
        cycle_hurdle_bps = (
            sum(PLAN["fee_bps"].values())
            + 2 * PLAN["slippage_bps"]
            + 2 * PLAN["min_net_bps"]
        )
        return {
            "plan": PLAN, "running": self.running, "aligned": self.aligned,
            "stats": {**self.stats, "closed_cycles": cycles, "closed_cycle_net_eur": cycle_net},
            "account": {key: value for key, value in account.items() if key != "history"},
            "baseline_eur": baseline,
            "advantage_eur": equity - baseline if equity is not None and baseline is not None else None,
            "cycle_hurdle_bps": cycle_hurdle_bps,
            "max_drawdown_eur": account.get("max_drawdown_eur", 0.0),
        }
