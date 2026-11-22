"""Transactional paper execution with one cash balance per quote currency.

USDT and USDC positions are real paper inventory, not EUR positions with a
different label. Every buy spends the quote balance, every sell returns the
quote balance, and an explicit FX conversion moves quote cash to another
quote. Nothing here can place an exchange order.
"""
from __future__ import annotations

import math
import sqlite3
from contextlib import closing
from pathlib import Path
from time import time

QUOTES = ("EUR", "USDT", "USDC")
DEFAULT_FX = {"EUR": 1.0, "USDT": 0.91, "USDC": 0.91}


def _positive(value, name):
    if not isinstance(value, (int, float)) or not math.isfinite(float(value)) or value <= 0:
        raise ValueError(f"{name} muss positiv und endlich sein.")
    return float(value)


class MultiQuotePaper:
    def __init__(self, path, *, fee_bps=10, fx=None):
        self.path = Path(path)
        if not isinstance(fee_bps, (int, float)) or not math.isfinite(float(fee_bps)) or fee_bps < 0:
            raise ValueError("Gebühr muss nicht-negativ und endlich sein.")
        self.fee = float(fee_bps) / 10_000
        self.fx = dict(DEFAULT_FX)
        if fx:
            self.fx.update({quote: _positive(rate, f"FX {quote}") for quote, rate in fx.items()})
        self.fx["EUR"] = 1.0
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS balances (quote TEXT PRIMARY KEY, cash REAL NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS positions (market TEXT PRIMARY KEY, quote TEXT NOT NULL, "
                       "symbol TEXT NOT NULL, quantity REAL NOT NULL, avg_price_quote REAL NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS trades (side TEXT, market TEXT, quote TEXT, symbol TEXT, "
                       "quantity REAL, price_quote REAL, amount_quote REAL, fee_quote REAL, fx_eur REAL, "
                       "created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
            db.execute("CREATE TABLE IF NOT EXISTS funding (id INTEGER PRIMARY KEY, ts REAL NOT NULL, "
                       "quote TEXT NOT NULL, amount_quote REAL NOT NULL, amount_eur REAL NOT NULL)")
            columns = {row[1] for row in db.execute("PRAGMA table_info(funding)")}
            if "note" not in columns:
                db.execute("ALTER TABLE funding ADD COLUMN note TEXT NOT NULL DEFAULT 'deposit'")
            for quote in QUOTES:
                db.execute("INSERT OR IGNORE INTO balances VALUES (?, 0)", (quote,))

    def set_fx(self, rates):
        for quote, rate in rates.items():
            if quote not in QUOTES:
                raise ValueError("Unbekannte Quote-Währung.")
            self.fx[quote] = _positive(rate, f"FX {quote}")
        self.fx["EUR"] = 1.0

    def deposit(self, quote, amount):
        if quote not in QUOTES:
            raise ValueError("Unbekannte Quote-Währung.")
        amount = _positive(amount, "Einzahlung")
        with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE balances SET cash=cash+? WHERE quote=?", (amount, quote))
            db.execute("INSERT INTO funding(ts, quote, amount_quote, amount_eur, note) "
                       "VALUES (?,?,?,?,?)", (time(), quote, amount, amount * self.fx[quote], "deposit"))

    def funding_rows(self):
        """Every deposit with its EUR value; the paper account's audited start capital."""
        with closing(sqlite3.connect(self.path)) as db, db:
            rows = db.execute("SELECT id, ts, quote, amount_quote, amount_eur, note "
                              "FROM funding ORDER BY id").fetchall()
        return [dict(id=row[0], ts=row[1], quote=row[2], amount_quote=row[3],
                     amount_eur=row[4], note=row[5]) for row in rows]

    def reconstruct_funding(self):
        """Write one audit row for a legacy ledger created before funding records.

        The amount follows from cash plus buys minus sells; balances and
        positions are not touched. It is marked so a report never presents the
        reconstruction as a booked deposit.
        """
        with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT COUNT(*) FROM funding").fetchone()[0]
            if existing:
                return {"reconstructed": False, "reason": "funding_record_exists"}
            buy = db.execute("SELECT COALESCE(SUM(amount_quote), 0) FROM trades WHERE side='BUY'").fetchone()[0]
            sell = db.execute("SELECT COALESCE(SUM(amount_quote), 0) FROM trades WHERE side='SELL'").fetchone()[0]
            balances = {quote: cash for quote, cash in db.execute("SELECT quote, cash FROM balances")}
            cash_eur = sum(balances.get(quote, 0.0) * self.fx[quote] for quote in balances)
            deposited = round(cash_eur + float(buy) - float(sell), 6)
            if deposited <= 0:
                return {"reconstructed": False, "reason": "no_deposit_evidence"}
            db.execute("INSERT INTO funding(ts, quote, amount_quote, amount_eur, note) "
                       "VALUES (?,?,?,?,?)", (time(), "EUR", deposited, deposited,
                                              "reconstructed_from_trades"))
        return {"reconstructed": True, "deposited_eur": deposited}

    def funding_source(self):
        rows = self.funding_rows()
        if not rows:
            return "none"
        if any(row["note"] == "reconstructed_from_trades" for row in rows):
            return "reconstructed"
        return "ledger"

    def deposited_eur(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            return float(db.execute("SELECT COALESCE(SUM(amount_eur), 0) FROM funding").fetchone()[0])

    def has_activity(self):
        """True once capital was deposited or a ticket was ever written."""
        with closing(sqlite3.connect(self.path)) as db, db:
            return bool(db.execute("SELECT (SELECT COUNT(*) FROM funding) + (SELECT COUNT(*) FROM trades) "
                                   "+ (SELECT COUNT(*) FROM positions)").fetchone()[0])

    def balances(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            return {quote: cash for quote, cash in db.execute("SELECT quote, cash FROM balances ORDER BY quote")}

    def position_count(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            return db.execute("SELECT COUNT(*) FROM positions").fetchone()[0]

    def buy(self, market, quote, symbol, amount_eur, price_quote):
        if quote not in QUOTES:
            raise ValueError("Unbekannte Quote-Währung.")
        amount_eur = _positive(amount_eur, "Betrag")
        price = _positive(price_quote, "Preis")
        fx = self.fx[quote]
        amount_quote = amount_eur / fx
        fee = amount_quote * self.fee
        quantity = (amount_quote - fee) / price
        if quantity <= 0:
            raise ValueError("Betrag ist zu klein.")
        with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            cash = db.execute("SELECT cash FROM balances WHERE quote=?", (quote,)).fetchone()[0]
            if amount_quote > cash + 1e-12:
                raise ValueError(f"Nicht genügend {quote}-Papierguthaben.")
            db.execute("UPDATE balances SET cash=cash-? WHERE quote=?", (amount_quote, quote))
            old = db.execute("SELECT quantity, avg_price_quote FROM positions WHERE market=?", (market,)).fetchone()
            if old:
                total = old[0] + quantity
                average = (old[0] * old[1] + quantity * price) / total
                db.execute("UPDATE positions SET quantity=?, avg_price_quote=? WHERE market=?",
                           (total, average, market))
            else:
                db.execute("INSERT INTO positions VALUES (?,?,?,?,?)", (market, quote, symbol, quantity, price))
            db.execute("INSERT INTO trades(side,market,quote,symbol,quantity,price_quote,amount_quote,fee_quote,fx_eur) "
                       "VALUES ('BUY',?,?,?,?,?,?,?,?)",
                       (market, quote, symbol, quantity, price, amount_quote, fee, fx))
        return {"market": market, "quote": quote, "quantity": quantity,
                "amount_quote": amount_quote, "fee_quote": fee, "price_quote": price}

    def sell(self, market, price_quote, fraction=1.0):
        price = _positive(price_quote, "Preis")
        if not 0 < fraction <= 1:
            raise ValueError("Anteil muss zwischen 0 und 1 liegen.")
        with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT quote, symbol, quantity FROM positions WHERE market=?", (market,)).fetchone()
            if not row:
                raise ValueError("Keine Papier-Position vorhanden.")
            quote, symbol, quantity = row
            sold = quantity * fraction
            fee = sold * price * self.fee
            proceeds = sold * price - fee
            db.execute("UPDATE balances SET cash=cash+? WHERE quote=?", (proceeds, quote))
            if fraction == 1:
                db.execute("DELETE FROM positions WHERE market=?", (market,))
            else:
                db.execute("UPDATE positions SET quantity=? WHERE market=?", (quantity - sold, market))
            db.execute("INSERT INTO trades(side,market,quote,symbol,quantity,price_quote,amount_quote,fee_quote,fx_eur) "
                       "VALUES ('SELL',?,?,?,?,?,?,?,?)",
                       (market, quote, symbol, sold, price, proceeds + fee, fee, self.fx[quote]))
        return {"market": market, "quote": quote, "quantity": sold,
                "proceeds_quote": proceeds, "fee_quote": fee}

    def convert(self, source, target, amount_quote):
        """Convert quote cash using EUR cross-rates; both balances change atomically."""
        if source not in QUOTES or target not in QUOTES or source == target:
            raise ValueError("Ungültiges Währungspaar.")
        amount = _positive(amount_quote, "Umtauschbetrag")
        received = amount * self.fx[source] / self.fx[target] * (1 - self.fee)
        with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            cash = db.execute("SELECT cash FROM balances WHERE quote=?", (source,)).fetchone()[0]
            if amount > cash + 1e-12:
                raise ValueError(f"Nicht genügend {source}-Papierguthaben.")
            db.execute("UPDATE balances SET cash=cash-? WHERE quote=?", (amount, source))
            db.execute("UPDATE balances SET cash=cash+? WHERE quote=?", (received, target))
        return {"source": source, "target": target, "spent": amount, "received": received,
                "rate": received / amount}

    def position_rows(self):
        """Every open position with its symbol, including those without a mark."""
        with closing(sqlite3.connect(self.path)) as db, db:
            return [{"market": market, "symbol": symbol}
                    for market, symbol in db.execute(
                        "SELECT market, symbol FROM positions ORDER BY market")]

    def snapshot(self, prices, fx=None):
        """Mark positions in EUR; ``prices`` maps market to quote price."""
        rates = dict(self.fx)
        if fx:
            rates.update(fx)
        with closing(sqlite3.connect(self.path)) as db, db:
            balances = {quote: cash for quote, cash in db.execute("SELECT quote, cash FROM balances")}
            rows = db.execute("SELECT market, quote, symbol, quantity, avg_price_quote "
                              "FROM positions ORDER BY market").fetchall()
            trades = db.execute("SELECT side, market, quote, symbol, quantity, price_quote, fee_quote, created_at "
                                "FROM trades ORDER BY rowid DESC LIMIT 50").fetchall()
        positions, unpriced = [], []
        unpriced_cost_eur = 0.0
        cash_eur = sum(balances.get(quote, 0.0) * rates.get(quote, 1.0) for quote in balances)
        value = cash_eur
        for market, quote, symbol, quantity, average in rows:
            price = prices.get(market)
            if price is None or not math.isfinite(float(price)):
                unpriced.append(market)
                unpriced_cost_eur += quantity * average * rates[quote]
                continue
            value_quote = quantity * float(price)
            positions.append({"market": market, "quote": quote, "symbol": symbol,
                              "quantity": quantity, "avg_price_quote": average,
                              "price_quote": float(price), "value_quote": value_quote,
                              "value_eur": value_quote * rates[quote]})
            value += value_quote * rates[quote]
        return {"cash_by_quote": balances, "fx": rates, "positions": positions,
                "unpriced": unpriced, "unpriced_count": len(unpriced),
                "unpriced_cost_eur": unpriced_cost_eur,
                "cash_eur": cash_eur, "positions_eur": value - cash_eur,
                "start_capital_eur": self.deposited_eur(), "equity_eur": value,
                "trades": [dict(zip(("side", "market", "quote", "symbol", "quantity", "price_quote",
                                     "fee_quote", "created_at"), trade)) for trade in trades],
                "paper_only": True}


def split_budget(budget_eur, markets, *, max_positions=50, max_share=0.05, min_ticket=1.0):
    """Split EUR across markets, respecting a per-position cap and minimum ticket."""
    budget = _positive(budget_eur, "Budget")
    max_positions = max(1, min(int(max_positions), 400))
    selected = list(markets)[:max_positions]
    if not selected:
        return {"budget_eur": budget, "deployed_eur": 0.0, "cash_eur": budget, "allocations": []}
    weights = [max(1.0, float(row.get("score") or 0)) for row in selected]
    total = sum(weights)
    cap = budget * min(max(float(max_share), 0.01), 1.0)
    allocations = []
    for row, weight in zip(selected, weights):
        amount = round(min(cap, budget * weight / total), 2)
        if amount >= min_ticket:
            allocations.append({"market": row.get("pair") or row["symbol"], "quote": row["quote"],
                                "symbol": row["symbol"], "amount_eur": amount,
                                "paper_eligible": bool(row.get("paper_eligible"))})
    deployed = round(sum(row["amount_eur"] for row in allocations), 2)
    return {"budget_eur": budget, "deployed_eur": deployed, "cash_eur": round(budget - deployed, 2),
            "allocations": allocations}
