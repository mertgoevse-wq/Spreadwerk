import contextlib
import gzip
import io
import json
from datetime import date, datetime, timezone
import os
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import research
from research_staging import ArchiveStaging


DATES = (date(2026, 8, 1), date(2026, 9, 1))


def quote_archive(day, venue, ticks):
    start = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()) * 1_000_000
    rows = ["exchange,symbol,timestamp,local_timestamp,ask_amount,ask_price,bid_price,bid_amount"]
    symbol = "BTC/EUR" if venue == "kraken" else "BTC-EUR"
    for offset, ask, bid, size in ticks:
        timestamp = start + offset
        rows.append(f"{venue},{symbol},{timestamp},{timestamp},{size},{ask},{bid},{size}")
    return io.BytesIO(gzip.compress(("\n".join(rows) + "\n").encode()))


def opener(quotes):
    def open_file(request, timeout):
        parts = request.full_url.split("/")
        venue = parts[-6]
        day = date(*map(int, parts[-4:-1]))
        ticks = quotes.get((day, venue))
        if ticks is None:
            raise HTTPError(request.full_url, 404, "Missing", {}, None)
        return quote_archive(day, venue, ticks)

    return open_file


@contextlib.contextmanager
def archive_fixture(quotes):
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(research, "_sample_days", return_value=DATES),
        patch.object(research, "SYMBOLS", ("BTC",)),
        patch.object(research, "urlopen", side_effect=opener(quotes)),
    ):
        yield Path(directory)


class QuoteResearchTests(unittest.TestCase):
    def test_holdout_uses_only_earlier_calibration_and_scores_latency(self):
        train, holdout = DATES
        quotes = {
            (train, "kraken"): [(0, 100, 99.99, 1), (250_000, 101, 100.99, 1)],
            (train, "coinbase"): [(0, 105.01, 105, 1), (250_000, 105.01, 105, 1)],
            (holdout, "kraken"): [(0, 100, 99.99, 1), (250_000, 100, 99.99, 0.001)],
            (holdout, "coinbase"): [(0, 105.01, 105, 1), (250_000, 105.01, 105, 1)],
        }
        with archive_fixture(quotes) as directory:
            report = research.run_research(directory)
            self.assertEqual(json.loads(Path(report["report_path"]).read_text(encoding="utf-8")), report)
        self.assertEqual(report["training_dates"], ["2026-08-01"])
        self.assertEqual(report["holdout_dates"], ["2026-09-01"])
        self.assertEqual(report["training_rows"], 1)
        self.assertEqual(report["holdout_rows"], 1)
        route = report["results"]["BTC-EUR"]["kraken_to_coinbase"]
        self.assertGreater(route["calibrated_buffer_bps"], 90)
        self.assertEqual(route["holdout"]["signals"], 1)
        self.assertEqual(route["holdout"]["unavailable_after_delay"], 1)
        self.assertEqual(route["holdout"]["positive_after_delay"], 0)

    def test_quotes_arriving_after_decision_are_unavailable_at_decision(self):
        quotes = {
            (day, venue): [(600_000, 100, 99, 1)]
            for day in DATES for venue in ("kraken", "coinbase")
        }
        with archive_fixture(quotes) as directory:
            report = research.run_research(directory)
        self.assertEqual(report["training_rows"], 1)
        self.assertEqual(report["holdout_rows"], 1)
        self.assertEqual(report["results"]["BTC-EUR"]["kraken_to_coinbase"]["holdout"]["paired_delay_rows"], 0)

    def test_missing_holdout_venue_does_not_reclassify_training_data(self):
        train, holdout = DATES
        quotes = {
            (train, "kraken"): [(0, 100, 99.99, 1)],
            (train, "coinbase"): [(0, 105.01, 105, 1)],
            (holdout, "kraken"): [(0, 100, 99.99, 1)],
        }
        with archive_fixture(quotes) as directory:
            previous = directory / "research_report.json"
            previous.write_text("{}", encoding="utf-8")
            report = research.run_research(directory)
            self.assertEqual(previous.read_text(encoding="utf-8"), "{}")
        self.assertEqual(report["evidence"], "quote_replay_partial")
        self.assertFalse(report["persisted"])
        self.assertEqual(report["holdout_rows"], 0)
        self.assertEqual(report["errors"][0]["date"], "2026-09-01")
        self.assertIn("404", report["errors"][0]["message"])

    def test_progress_and_cleanup_cover_downloads_and_leave_imports_in_place(self):
        quotes = {
            (day, venue): [(0, 100, 99, 1)]
            for day in DATES for venue in ("kraken", "coinbase")
        }
        progress = []
        with archive_fixture(quotes) as directory:
            local = directory / "historical_quotes" / DATES[0].isoformat() / "kraken-BTC-EUR.csv.gz"
            local.parent.mkdir(parents=True)
            original = quote_archive(DATES[0], "kraken", quotes[DATES[0], "kraken"]).getvalue()
            local.write_bytes(original)
            report = research.run_research(directory, progress=progress.append)
            self.assertEqual(local.read_bytes(), original)
            self.assertFalse(list((directory / ".research-staging").glob("run-*")))
        self.assertEqual((report["cleanup"]["created"], report["cleanup"]["deleted"]), (3, 3))
        self.assertTrue(report["cleanup"]["verified"])
        self.assertEqual(progress[-1]["percent"], 100)
        self.assertEqual(progress[-1]["processed_rows"], 2)
        first_work = next(event for event in progress if event["total"])
        self.assertEqual(first_work["pending_from"], "2026-08-01")
        self.assertEqual(first_work["pending_to"], "2026-09-01")
        self.assertIsNone(progress[-1]["pending_from"])

    def test_empty_run_preserves_previous_report(self):
        with archive_fixture({}) as directory:
            existing = directory / "research_report.json"
            existing.write_text('{"previous":true}', encoding="utf-8")
            report = research.run_research(directory)
            self.assertFalse(report["persisted"])
            self.assertEqual(json.loads(existing.read_text(encoding="utf-8")), {"previous": True})

    def test_cancellation_recovers_owned_abandoned_archives(self):
        cancel = Event()
        cancel.set()
        with archive_fixture({}) as directory:
            abandoned = directory / ".research-staging" / f"run-{'1' * 32}"
            abandoned.mkdir(parents=True)
            (abandoned / "spreadwerk-archive-staging-v1").write_text("1" * 32, encoding="ascii")
            (abandoned / f"archive-{'2' * 32}.csv.gz").write_bytes(b"partial")
            unowned = directory / ".research-staging" / f"run-{'3' * 32}" / f"archive-{'4' * 32}.csv.gz"
            unowned.parent.mkdir()
            unowned.write_bytes(b"user file")
            existing = directory / "research_report.json"
            existing.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "abgebrochen") as interrupted:
                research.run_research(directory, cancel=cancel)
            self.assertTrue(interrupted.exception.cleanup["verified"])
            self.assertEqual(interrupted.exception.cleanup["recovered"], 1)
            self.assertFalse(abandoned.exists())
            self.assertEqual(unowned.read_bytes(), b"user file")
            self.assertEqual(existing.read_text(encoding="utf-8"), "{}")

    def test_cancellation_during_download_removes_partial_archive(self):
        cancel = Event()

        class InterruptedDownload(io.BytesIO):
            def read(self, size=-1):
                if self.tell():
                    cancel.set()
                return super().read(min(64, size))

        with archive_fixture({}) as directory:
            response = InterruptedDownload(quote_archive(DATES[0], "kraken", [(0, 100, 99, 1)]).getvalue())
            with patch.object(research, "urlopen", return_value=response):
                with self.assertRaisesRegex(RuntimeError, "abgebrochen") as interrupted:
                    research.run_research(directory, cancel=cancel)
            self.assertTrue(response.closed)
            self.assertEqual(interrupted.exception.cleanup["created"], 1)
            self.assertEqual(interrupted.exception.cleanup["deleted"], 1)
            self.assertTrue(interrupted.exception.cleanup["verified"])
            self.assertFalse(list((directory / ".research-staging").glob("run-*")))

    def test_startup_cleanup_handles_missing_staging_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            audit = research.recover_research_staging(directory)
            self.assertTrue(audit["verified"])
            self.assertFalse((directory / ".research-staging").exists())

    def test_external_archive_staging_keeps_the_workspace_lock_local(self):
        with tempfile.TemporaryDirectory() as folder:
            data, external = Path(folder) / "data", Path(folder) / "external"
            data.mkdir()
            external.mkdir()
            with patch.dict(os.environ, {"SPREADWERK_ARCHIVE_DIR": str(external)}):
                with ArchiveStaging(data).run() as staging:
                    with staging.archive() as archive:
                        self.assertIn(external, archive.parents)
                        self.assertTrue((data / ".research-staging" / "research.lock").is_file())
                        self.assertFalse((external / "research.lock").exists())
                self.assertTrue(staging.audit()["verified"])
                self.assertFalse(archive.exists())

    def test_broad_catalog_plans_only_overlapping_archive_intervals(self):
        available = {
            "kraken": {"BTC": [(date(2020, 1, 1), date(2026, 8, 2), "XBT-EUR"),
                               (date(2026, 8, 2), date(2026, 10, 1), "BTC-EUR")]},
            "coinbase": {"BTC": [(date(2020, 1, 1), date(2026, 10, 1), "BTC-EUR")]},
            "bitstamp": {"BTC": [(date(2026, 8, 2), date(2026, 10, 1), "BTCEUR")]},
            "bitvavo": {},
            "binance": {},
        }
        quotes = {(day, venue): [(0, 100, 99, 1)] for day in DATES for venue in available}
        with archive_fixture(quotes) as directory, patch.object(research, "discover", return_value=(available, {})):
            report = research.run_research(directory, sample_months=None)
        first, second = report["coverage"]
        self.assertEqual(set(first["venues"]), {"kraken", "coinbase"})
        self.assertTrue(first["venues"]["kraken"]["source"].endswith("/XBT-EUR.csv.gz"))
        self.assertTrue(second["venues"]["bitstamp"]["source"].endswith("/BTCEUR.csv.gz"))


if __name__ == "__main__":
    unittest.main()
