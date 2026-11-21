from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from survivorship import (audit_series, coverage, import_csv, listed_on, load_registry,
                          point_in_time, validate)

START = int(datetime(2020, 1, 1, tzinfo=UTC).timestamp())


def bars(count=300, start=START):
    return [type("Bar", (), {"start": start + index * 86_400, "close": 10.0})()
            for index in range(count)]


class RegistryTests(unittest.TestCase):
    def test_validate_rejects_bad_dates_and_duplicates(self):
        payload = {"titles": [
            {"symbol": "AAA", "first_trade": "2010-01-01", "last_trade": "2015-01-01"},
            {"symbol": "AAA", "first_trade": "2010-01-01", "last_trade": "2015-01-01"},
            {"symbol": "BBB", "first_trade": "2020-01-01", "last_trade": "2019-01-01"},
            {"symbol": "CCC", "first_trade": "2020-01-01"},
        ]}
        result = validate(payload)
        self.assertEqual([row["symbol"] for row in result["titles"]], ["AAA"])
        self.assertEqual(len(result["rejected"]), 3)

    def test_csv_import_builds_a_valid_registry(self):
        text = ("symbol,name,first_trade,last_trade,reason\n"
                "TWTR,Twitter,2013-11-07,2022-10-27,acquisition\n")
        result = import_csv(text)
        self.assertEqual(result["titles"][0]["symbol"], "TWTR")
        self.assertEqual(result["source"], "csv")

    def test_missing_registry_is_reported_not_invented(self):
        with tempfile.TemporaryDirectory() as temp:
            result = load_registry(Path(temp) / "delisted.json")
        self.assertFalse(result["exists"])
        self.assertEqual(result["titles"], [])

    def test_listed_on_respects_the_interval(self):
        title = {"first_trade": "2013-11-07", "last_trade": "2022-10-27"}
        self.assertTrue(listed_on(title, "2020-01-01"))
        self.assertFalse(listed_on(title, "2023-01-01"))
        self.assertFalse(listed_on(title, "2010-01-01"))


class UniverseTests(unittest.TestCase):
    def setUp(self):
        self.registry = {"titles": [
            {"symbol": "OLD", "name": "Old Co", "first_trade": "2019-01-01",
             "last_trade": "2021-01-01", "reason": "bankruptcy"}]}

    def test_point_in_time_names_a_listed_title_without_bars(self):
        series = {"NEW": bars(400)}
        day = datetime(2020, 6, 1, tzinfo=UTC).date().isoformat()
        result = point_in_time(series, self.registry, day)
        self.assertIn("OLD", result["missing_bars"])
        self.assertFalse(result["complete"])

    def test_after_delisting_the_title_is_not_missing(self):
        series = {"NEW": bars(900)}
        day = datetime(2023, 6, 1, tzinfo=UTC).date().isoformat()
        result = point_in_time(series, self.registry, day)
        self.assertEqual(result["missing_bars"], [])
        self.assertTrue(result["complete"])

    def test_coverage_never_claims_a_complete_survivorship_feed(self):
        result = coverage(["NEW", "OTHER"], self.registry)
        self.assertFalse(result["survivorship_complete"])
        self.assertEqual(result["delisted_registered"], 1)

    def test_audit_separates_priced_and_missing_titles(self):
        result = audit_series({"NEW": bars(400)}, self.registry)
        self.assertEqual(result["priced_titles"], 1)
        self.assertEqual(result["missing_bars"][0]["symbol"], "OLD")


if __name__ == "__main__":
    unittest.main()
