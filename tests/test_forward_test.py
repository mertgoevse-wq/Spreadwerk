from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from forward_test import (collect_trades, evaluate, fifo_realized, load_registration,
                          register, status)

START = datetime(2026, 1, 1, tzinfo=UTC)


def make_db(path, rows):
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE trades (side TEXT, market TEXT, quote TEXT, "
                           "symbol TEXT, quantity REAL, price_quote REAL, amount_quote REAL, "
                           "fee_quote REAL, fx_eur REAL, created_at TEXT)")
        connection.executemany("INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        connection.commit()


class FifoTests(unittest.TestCase):
    def test_a_round_trip_realises_its_gain(self):
        trades = [
            {"side": "BUY", "market": "X", "quantity": 2, "amount": 20, "fee": 0.02,
             "fx": 1.0, "created_at": START},
            {"side": "SELL", "market": "X", "quantity": 2, "amount": 30, "fee": 0.03,
             "fx": 1.0, "created_at": START + timedelta(days=1)},
        ]
        realized = fifo_realized(trades)
        self.assertEqual(len(realized), 1)
        self.assertAlmostEqual(realized[0]["pnl_eur"], 9.95, places=6)

    def test_partial_sells_use_the_oldest_lot_first(self):
        trades = [
            {"side": "BUY", "market": "X", "quantity": 1, "amount": 10, "fee": 0,
             "fx": 1.0, "created_at": START},
            {"side": "BUY", "market": "X", "quantity": 1, "amount": 20, "fee": 0,
             "fx": 1.0, "created_at": START + timedelta(days=1)},
            {"side": "SELL", "market": "X", "quantity": 1, "amount": 15, "fee": 0,
             "fx": 1.0, "created_at": START + timedelta(days=2)},
        ]
        realized = fifo_realized(trades)
        self.assertAlmostEqual(realized[0]["pnl_eur"], 5.0, places=6)

    def test_open_positions_do_not_create_realised_pnl(self):
        trades = [{"side": "BUY", "market": "X", "quantity": 1, "amount": 10,
                   "fee": 0, "fx": 1.0, "created_at": START}]
        self.assertEqual(fifo_realized(trades), [])


class RegistrationTests(unittest.TestCase):
    def test_registration_is_written_once_and_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            first = register(temp, horizon_months=6, min_trades=30,
                             baseline={"mean_monthly_pct": 0.1})
            second = register(temp, horizon_months=12, min_trades=99)
            self.assertEqual(second["horizon_months"], 6)
            self.assertEqual(second["started_at"], first["started_at"])
            self.assertEqual(load_registration(temp)["min_trades"], 30)


class StatusTests(unittest.TestCase):
    def test_no_registration_is_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(status(temp)["status"], "unregistered")

    def test_too_few_trades_is_insufficient(self):
        with tempfile.TemporaryDirectory() as temp:
            register(temp, started_at=START, min_trades=30)
            payload = status(temp, now=START + timedelta(days=10), database=Path(temp) / "none.db")
            self.assertEqual(payload["status"], "insufficient_trades")
            self.assertEqual(payload["closed_trades"], 0)
            self.assertFalse(payload["promotion_allowed"])

    def test_a_large_loss_raises_a_drawdown_alert(self):
        with tempfile.TemporaryDirectory() as temp:
            register(temp, started_at=START, min_trades=2, capital_eur=100.0)
            rows = [
                ("BUY", "X", "EUR", "X", 10, 10, 100, 0.1, 1.0, START.isoformat()),
                ("SELL", "X", "EUR", "X", 10, 5, 50, 0.05, 1.0,
                 (START + timedelta(days=1)).isoformat()),
            ]
            make_db(Path(temp) / "paper-multi-live.db", rows)
            payload = status(temp, now=START + timedelta(days=2))
            self.assertEqual(payload["status"], "drift_alert")
            self.assertLess(payload["realized_pct"], -20)

    def test_completed_horizon_requires_the_minimum_trades(self):
        with tempfile.TemporaryDirectory() as temp:
            register(temp, started_at=START, min_trades=1, horizon_months=6)
            rows = [
                ("BUY", "X", "EUR", "X", 1, 10, 10, 0.01, 1.0, START.isoformat()),
                ("SELL", "X", "EUR", "X", 1, 11, 11, 0.01, 1.0,
                 (START + timedelta(days=2)).isoformat()),
            ]
            make_db(Path(temp) / "paper-multi-live.db", rows)
            payload = status(temp, now=START + timedelta(days=200))
            self.assertEqual(payload["status"], "completed")
            self.assertEqual(payload["closed_trades"], 1)


class CollectTests(unittest.TestCase):
    def test_collect_respects_the_start_date(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "trades.db"
            make_db(path, [
                ("BUY", "X", "EUR", "X", 1, 10, 10, 0, 1.0, (START - timedelta(days=5)).isoformat()),
                ("BUY", "X", "EUR", "X", 1, 10, 10, 0, 1.0, START.isoformat()),
            ])
            rows = collect_trades(path, since=START)
            self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
