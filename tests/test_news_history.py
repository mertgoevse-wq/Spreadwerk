import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError

from news_history import NewsHistory


def article(url, seen, title="crypto headline"):
    return {"url": url, "seendate": seen, "title": title, "domain": "example.com"}


class NewsHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.payloads = []
        self.path = Path(self.tmp.name) / "news.db"

    def build(self, **kwargs):
        def fetch(start, end):
            self.payloads.append((start, end))
            return {"articles": kwargs.get("articles", [])}

        return NewsHistory(self.path, fetch=fetch, sleep=lambda _s: None, interval_s=0, **{
            key: value for key, value in kwargs.items() if key != "articles"})

    def window(self, day=1):
        start = datetime(2021, 1, day, tzinfo=UTC)
        return start, start + timedelta(days=1)

    def test_import_dedupes_canonical_urls_and_keeps_first_seen(self):
        history = self.build(articles=[
            article("https://www.example.com/a/", "20210101T101500Z"),
            article("https://example.com/a", "20210101T121500Z"),
            article("https://example.com/b", "not-a-date"),
            {"url": None, "seendate": "20210101T101500Z"},
            article("https://example.com/c", "20210101T131500Z"),
        ])
        result = history.import_window(*self.window())
        self.assertEqual((result["inserted"], result["duplicates"]), (2, 1))
        self.assertEqual(result["error"], "unknown_timestamp_or_url:2")
        self.assertEqual(result["status"], "error")
        known = history.articles_known_at(datetime(2021, 1, 1, 11, tzinfo=UTC), lookback_hours=48)
        self.assertEqual([row["url"] for row in known], ["example.com/a"])
        self.assertEqual(known[0]["seen_utc"], "2021-01-01T10:15:00+00:00")

    def test_complete_window_is_reused_not_refetched(self):
        history = self.build(articles=[article("https://example.com/a", "20210101T101500Z")])
        first = history.import_window(*self.window())
        second = history.import_window(*self.window())
        self.assertEqual(first["status"], "ok")
        self.assertEqual(second["status"], "reused")
        self.assertEqual(len(self.payloads), 1)

    def test_truncated_and_failed_windows_stay_visible(self):
        history = self.build(articles=[article(f"https://example.com/{i}", "20210101T101500Z")
                                       for i in range(250)])
        result = history.import_window(*self.window())
        self.assertTrue(result["truncated"])
        report = history.coverage(date(2021, 1, 1), date(2021, 1, 31))
        self.assertEqual(report["months_with_data"], 1)
        self.assertIn("2021-01", report["incomplete_months"])
        self.assertEqual(len(report["missing_months"]), 0)

    def test_backfill_resumes_and_reports_missing_months(self):
        history = self.build(articles=[article("https://example.com/a", "20210101T101500Z")])
        first = history.backfill(date(2021, 1, 1), date(2021, 1, 4), step_days=1, max_windows=2)
        self.assertEqual((first["imported"], first["reused"]), (2, 0))
        second = history.backfill(date(2021, 1, 1), date(2021, 1, 4), step_days=1)
        self.assertEqual((second["imported"], second["reused"]), (1, 2))
        report = history.coverage(date(2021, 1, 1), date(2021, 3, 31))
        self.assertEqual(report["months_with_data"], 1)
        self.assertEqual(report["missing_months"], ["2021-02", "2021-03"])

    def test_stop_and_rate_limit_errors_are_recorded(self):
        calls = []

        def fetch(start, end):
            calls.append(start)
            raise OSError("offline")

        history = NewsHistory(self.path, fetch=fetch, sleep=lambda _s: None, interval_s=0,
                              retries=0)
        result = history.backfill(date(2021, 1, 1), date(2021, 1, 5), step_days=1, max_windows=2)
        self.assertEqual(result["failed"], 2)
        self.assertEqual(len(calls), 2)
        report = history.coverage(date(2021, 1, 1), date(2021, 1, 5))
        self.assertEqual(report["months"]["2021-01"]["failed"], 2)

    def test_throttled_window_is_retried_with_backoff(self):
        calls = []

        def fetch(start, end):
            calls.append(start)
            if len(calls) == 1:
                raise HTTPError("https://example.test", 429, "slow down", {}, None)
            return {"articles": [article("https://example.com/a", "20210101T101500Z")]}

        history = NewsHistory(self.path, fetch=fetch, sleep=lambda _s: None, interval_s=0,
                              retries=1, backoff_s=0)
        result = history.import_window(*self.window())
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(calls), 2)

    def test_repeated_throttling_is_recorded_not_silently_dropped(self):
        def fetch(start, end):
            raise HTTPError("https://example.test", 429, "slow down", {}, None)

        history = NewsHistory(self.path, fetch=fetch, sleep=lambda _s: None, interval_s=0,
                              retries=0, backoff_s=0)
        result = history.import_window(*self.window())
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["error"], "HTTP 429")

    def test_decision_gate_rejects_naive_time(self):
        history = self.build()
        with self.assertRaises(ValueError):
            history.articles_known_at(datetime(2021, 1, 1))


if __name__ == "__main__":
    unittest.main()
