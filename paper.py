import math
import sqlite3
from contextlib import closing
from pathlib import Path

FEE = 0.001
SYMBOLS = {'BTC', 'ETH', 'SOL', 'XRP'}

class PaperAccount:
    def __init__(self, path):
        self.path = Path(path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY CHECK(id=1), cash REAL NOT NULL)')
            db.execute('INSERT OR IGNORE INTO account VALUES (1, 10000)')
            db.execute('CREATE TABLE IF NOT EXISTS positions (symbol TEXT PRIMARY KEY, quantity REAL NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS trades (side TEXT, symbol TEXT, quantity REAL, price_eur REAL, fee_eur REAL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)')
    def _validate(self, symbol, price):
        if symbol not in SYMBOLS or not math.isfinite(price) or price <= 0:
            raise ValueError('Ungültiger Markt oder Preis')
    def buy(self, symbol, amount, price):
        self._validate(symbol, price)
        if not math.isfinite(amount) or amount <= 0:
            raise ValueError('Ungültiger Betrag')
        with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            cash = db.execute('SELECT cash FROM account WHERE id=1').fetchone()[0]
            if amount > cash: raise ValueError('Nicht genügend Paper-Guthaben')
            fee = amount * FEE
            quantity = (amount-fee) / price
            db.execute('UPDATE account SET cash=cash-? WHERE id=1', (amount,))
            db.execute('INSERT INTO positions VALUES (?,?) ON CONFLICT(symbol) DO UPDATE SET quantity=quantity+excluded.quantity', (symbol, quantity))
            db.execute('INSERT INTO trades(side,symbol,quantity,price_eur,fee_eur) VALUES (?,?,?,?,?)', ('BUY',symbol,quantity,price,fee))
    def sell(self, symbol, price):
        self._validate(symbol, price)
        with closing(sqlite3.connect(self.path, timeout=10, isolation_level=None)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT quantity FROM positions WHERE symbol=?', (symbol,)).fetchone()
            if not row or row[0] <= 0: raise ValueError('Keine Paper-Position vorhanden')
            quantity = row[0]
            fee = quantity * price * FEE
            db.execute('UPDATE account SET cash=cash+? WHERE id=1', (quantity*price-fee,))
            db.execute('DELETE FROM positions WHERE symbol=?', (symbol,))
            db.execute('INSERT INTO trades(side,symbol,quantity,price_eur,fee_eur) VALUES (?,?,?,?,?)', ('SELL',symbol,quantity,price,fee))
    def snapshot(self, prices):
        with closing(sqlite3.connect(self.path)) as db, db:
            cash = db.execute('SELECT cash FROM account WHERE id=1').fetchone()[0]
            rows = db.execute('SELECT symbol, quantity FROM positions ORDER BY symbol').fetchall()
            trades = db.execute('SELECT side,symbol,quantity,price_eur,fee_eur,created_at FROM trades ORDER BY rowid DESC LIMIT 30').fetchall()
        positions = []
        for symbol, quantity in rows:
            price = prices.get(symbol)
            positions.append({'symbol':symbol,'quantity':quantity,'price_eur':price,'value_eur':quantity*price if price else None})
        equity = cash + sum(p['value_eur'] for p in positions) if all(p['value_eur'] is not None for p in positions) else None
        return {'cash_eur':cash,'equity_eur':equity,'positions':positions,'trades':[dict(zip(('side','symbol','quantity','price_eur','fee_eur','created_at'), t)) for t in trades]}

