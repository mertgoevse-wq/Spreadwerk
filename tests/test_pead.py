from __future__ import annotations

import unittest
from datetime import UTC, datetime

from model_features import Bar
from pead import (evaluate, event_returns, global_non_overlapping_rows,
                  non_overlapping_rows, parse_filings, parse_tickers, placebo_test)

START = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp())


def bars(count=400, jump=0.0, jump_at=None):
    out, price = [], 100.0
    events = {100, 140, 180, 220, 260, 300}
    for index in range(count):
        open_ = price
        close = price * (1.01 if index % 20 == 0 else 1.0005)
        if index in (jump_at if jump_at is not None else events):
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


class RobustnessTests(unittest.TestCase):
    def test_non_overlapping_drops_a_later_overlapping_event(self):
        rows = [{"symbol": "A", "entry": "2024-01-02", "exit": "2024-02-01",
                 "entry_index": 10, "exit_index": 20},
                {"symbol": "A", "entry": "2024-02-02", "exit": "2024-03-01",
                 "entry_index": 19, "exit_index": 30},
                {"symbol": "A", "entry": "2024-04-01", "exit": "2024-05-01",
                 "entry_index": 31, "exit_index": 40},
                {"symbol": "B", "entry": "2024-02-02", "exit": "2024-03-01",
                 "entry_index": 19, "exit_index": 30}]
        kept = non_overlapping_rows(rows)
        self.assertEqual([(row["symbol"], row["entry_index"]) for row in kept],
                         [("A", 10), ("B", 19), ("A", 31)])
        global_kept = global_non_overlapping_rows(rows)
        self.assertEqual(len(global_kept), 3)

    def test_global_calendar_uses_dates_not_per_symbol_bar_indices(self):
        # A is a long history, B starts much later.  Their first bar indices are
        # both 1, but the dates are four years apart; the global calendar must
        # not treat them as simultaneous.
        rows = [{"symbol": "A", "entry": "2020-01-02", "exit": "2020-03-02",
                 "entry_index": 1, "exit_index": 40},
                {"symbol": "B", "entry": "2024-01-02", "exit": "2024-03-02",
                 "entry_index": 1, "exit_index": 40}]
        self.assertEqual(len(global_non_overlapping_rows(rows)), 2)

    def test_placebo_is_reproducible_and_has_a_valid_p_value(self):
        events = [{"date": iso(index)} for index in (100, 140, 180, 220, 260, 300)]
        source = bars(jump=0.04, jump_at=tuple(index + 1 for index in (100, 140, 180, 220, 260, 300)))
        market = bars(jump=0.0)
        rows = [row for row in event_returns(source, events, market, hold=20)
                if row["long"]]
        for row in rows:
            row["symbol"] = "TEST"
        first = placebo_test(rows, {"TEST": source}, market, hold=20, draws=40, seed=7)
        second = placebo_test(rows, {"TEST": source}, market, hold=20, draws=40, seed=7)
        self.assertEqual(first["status"], "ok")
        self.assertEqual(first["p_value"], second["p_value"])
        self.assertGreaterEqual(first["p_value"], 0)
        self.assertLessEqual(first["p_value"], 1)
        self.assertTrue(first["survives"])

    def test_placebo_without_an_edge_is_not_significant(self):
        source, market = bars(jump=0.0), bars(jump=0.0)
        events = [{"date": iso(index)} for index in (100, 140, 180, 220, 260, 300)]
        rows = event_returns(source, events, market, hold=20)
        for row in rows:
            row["symbol"] = "TEST"
        result = placebo_test(rows, {"TEST": source}, market, hold=20, draws=80, seed=11)
        self.assertGreater(result["p_value"], 0.10)
        self.assertFalse(result["survives"])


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
        self.assertIn("entry_index", result["rows"][0])
        self.assertIn("exit_index", result["rows"][0])


if __name__ == "__main__":
    unittest.main()
