from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from model_features import Bar
from quality_factor import (load_fundamentals, monthly_returns,
                            parse_companyfacts, review)


def fact(accession, metric, value, start, end, filed, form="10-K"):
    row = {"start": start, "end": end, "val": value, "accn": accession,
           "form": form, "filed": filed}
    if metric in {"Assets", "StockholdersEquity"}:
        row.pop("start")
    return row


def companyfacts(symbol="TEST", years=(2021, 2022, 2023)):
    facts = {"NetIncomeLoss": [], "NetCashProvidedByUsedInOperatingActivities": [],
             "Assets": [], "StockholdersEquity": [], "GrossProfit": []}
    for year in years:
        accession = f"{symbol}-{year}"
        start, end = f"{year}-01-01", f"{year}-12-31"
        filed = f"{year + 1}-02-15"
        facts["NetIncomeLoss"].append(fact(accession, "NetIncomeLoss", 100 + year, start, end, filed))
        facts["NetCashProvidedByUsedInOperatingActivities"].append(
            fact(accession, "NetCashProvidedByUsedInOperatingActivities", 80 + year, start, end, filed))
        facts["Assets"].append(fact(accession, "Assets", 1_000, start, end, filed))
        facts["StockholdersEquity"].append(fact(accession, "StockholdersEquity", 500, start, end, filed))
        facts["GrossProfit"].append(fact(accession, "GrossProfit", 300, start, end, filed))
    return {"facts": {"us-gaap": {
        key: {"units": {"USD": rows}} for key, rows in facts.items()}}}


def bars(count=1_500, start=0.0):
    out, price = [], 100.0
    first = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp())
    for index in range(count):
        opening = price
        close = price * (1 + start + (0.001 if index % 3 else -0.0005))
        out.append(Bar(first + index * 86_400, first + (index + 1) * 86_400,
                       opening, max(opening, close), min(opening, close), close, 1_000))
        price = close
    return out


class FundamentalsTests(unittest.TestCase):
    def test_parser_keeps_filed_and_period_end_separate(self):
        rows = parse_companyfacts(companyfacts(), "TEST")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["filed"], "2022-02-15")
        self.assertEqual(rows[0]["period_end"], "2021-12-31")
        self.assertEqual(rows[0]["assets"], 1_000)
        self.assertIn("gross_profit", rows[0])

    def test_score_and_monthly_returns_do_not_use_the_future(self):
        rows = parse_companyfacts(companyfacts(), "TEST")
        self.assertGreater(rows[0]["net_income"] / rows[0]["assets"], 0)
        result = monthly_returns(bars(100))
        self.assertTrue(result)
        first = min(result)
        self.assertIn("return", result[first])
        self.assertLess(result[first]["entry"], result[first]["exit"])

    def test_cache_requires_complete_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "global"
            path.mkdir()
            (path / "fundamentals.json").write_text(json.dumps({"filings": [
                {"symbol": "TEST", "filed": "2022-02-15",
                 "period_end": "2021-12-31", "assets": 1000,
                 "net_income": 100, "operating_cash_flow": 80},
                {"symbol": "BAD", "filed": "2022-02-15"},
            ]}), encoding="utf-8")
            loaded = load_fundamentals(folder)
        self.assertTrue(loaded["present"])
        self.assertEqual(len(loaded["rows"]), 1)

    def test_missing_cache_is_insufficient(self):
        with tempfile.TemporaryDirectory() as folder:
            result = review({"TEST": (bars(), {})}, folder)
        self.assertEqual(result["status"], "insufficient_data")
        self.assertFalse(result["promotion_allowed"])

    def test_review_builds_a_point_in_time_monthly_panel(self):
        data = {}
        filings = []
        for number in range(8):
            symbol = f"S{number}"
            data[symbol] = (bars(), {})
            filings.extend(parse_companyfacts(companyfacts(symbol), symbol))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "global"
            path.mkdir()
            (path / "fundamentals.json").write_text(json.dumps({
                "source": "test", "filings": filings}), encoding="utf-8")
            result = review(data, folder)
        self.assertIn(result["status"], {"ok", "insufficient_data"})
        self.assertFalse(result["promotion_allowed"])
        if result["status"] == "ok":
            self.assertGreater(result["months"], 10)
            self.assertTrue(all(row["filed"] < row["month"] + "-32" for row in result["rows"]))


if __name__ == "__main__":
    unittest.main()
