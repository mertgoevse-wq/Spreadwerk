from __future__ import annotations

import unittest
from datetime import UTC, datetime

from model_features import Bar
from pead import (evaluate, event_returns, parse_filings, parse_tickers)

START = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp())


def bars(count=400, jump=0.0):
    out, price = [], 100.0
    for index in range(count):
        open_ = price
        close = price * (1.01 if index % 20 == 0 else 1.0005)
        if index in {100, 140, 180, 220, 260, 300}:
            close = price * (1 + jump)
        out.append(Bar(START + index * 86_400, START + (index + 1) * 86_400,
                       open_, max(open_, close), min(open_, close), close, 1_000))
        price = close
    return out


def iso(index):
    return datetime.fromtimestamp(START + index * 86_400, UTC).date().isoformat()


class EdgarParsingTests(unittest.TestCase):
    def test_ticker_map_skips_invalid_rows(self):
        payload = {"0": {"cik_str": 320193, "ticker": "AAPL"},
                   "1": {"cik_str": None, "ticker": "BROKEN"}}
        self.assertEqual(parse_tickers(payload), {"AAPL": 320193})

    def test_only_8k_item_202_is_an_earnings_event(self):
        payload = {"filings": {"recent": {
            "form": ["8-K", "8-K", "10-Q", "8-K"],
            "filingDate": ["2024-01-02", "2024-02-02", "2024-03-02", "2024-04-02"],
            "items": ["2.02,9.01", "5.02", "", "2.02"],
            "accessionNumber": ["a", "b", "c", "d"]}}}
        events = parse_filings(payload)
        self.assertEqual([row["date"] for row in events], ["2024-01-02", "2024-04-02"])

    def test_malformed_filings_raise(self):
        with self.assertRaises(ValueError):
            parse_filings({"filings": {}})


class EventReturnTests(unittest.TestCase):
    def test_entry_is_the_open_after_the_filing_bar(self):
        source, market = bars(jump=0.05), bars(jump=0.0)
        events = [{"date": iso(100)}]
        rows = event_returns(source, events, market, hold=20, costs_bps=20)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertTrue(row["long"])
        self.assertEqual(row["entry"], iso(101))
        self.assertLess(row["net_pct"], row["gross_pct"])
        self.assertGreater(row["surprise"], 0)
        self.assertIsNotNone(row["market_pct"])
        self.assertAlmostEqual(row["excess_pct"],
                               row["net_pct"] - row["market_pct"], places=3)

    def test_a_negative_surprise_is_not_a_long(self):
        source, market = bars(jump=-0.05), bars(jump=0.0)
        rows = event_returns(source, [{"date": iso(100)}], market, hold=20)
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["long"])

    def test_unresolved_tail_is_dropped(self):
        source, market = bars(), bars(jump=0.0)
        rows = event_returns(source, [{"date": iso(len(source) - 5)}], market, hold=20)
        self.assertEqual(rows, [])

    def test_event_without_a_matching_bar_is_skipped(self):
        source, market = bars(), bars(jump=0.0)
        rows = event_returns(source, [{"date": "1999-01-01"}], market, hold=20)
        self.assertEqual(rows, [])


class EvaluationTests(unittest.TestCase):
    def test_too_few_events_is_insufficient_evidence(self):
        source, market = bars(), bars(jump=0.0)
        events = [{"date": iso(100)}]
        result = evaluate("TEST", source, events, market, hold=20)
        self.assertEqual(result["status"], "insufficient_evidence")

    def test_enough_events_produce_selection_and_holdout(self):
        source, market = bars(jump=0.03), bars(jump=0.0)
        events = [{"date": iso(index)} for index in (100, 140, 180, 220, 260, 300)]
        result = evaluate("TEST", source, events, market, hold=20)
        self.assertEqual(result["status"], "ok")
        self.assertIn("holdout", result)
        self.assertGreaterEqual(result["long_events"], 6)
        self.assertIn("drift", result)


if __name__ == "__main__":
    unittest.main()
