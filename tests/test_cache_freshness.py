from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cache_freshness import inspect_cache
from ecb_fx import EcbFx
from pead import load_events
from quality_factor import load_fundamentals


CSV = """TIME_PERIOD,CURRENCY,OBS_VALUE
2024-01-02,USD,1.10
2024-01-03,USD,1.11
"""


class CacheFreshnessTests(unittest.TestCase):
    def test_fresh_mtime_does_not_make_an_old_payload_fresh(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "earnings.json"
            old = (datetime.now(UTC) - timedelta(days=40)).isoformat()
            path.write_text(json.dumps({
                "source": "sec-edgar-8k-item-2.02",
                "fetched_at": old,
                "events": {"TEST": [{"date": "2024-01-02"}]},
            }), encoding="utf-8")
            # Touching the file changes mtime but not the data's age.
            os.utime(path, None)
            result = inspect_cache(path, max_age_seconds=7 * 24 * 3600,
                                   expected_source="sec-edgar-8k-item-2.02")
        self.assertFalse(result["fresh"])
        self.assertTrue(result["stale"])
        self.assertEqual(result["status"], "stale")
        self.assertGreater(result["age_seconds"], 7 * 24 * 3600)

    def test_wrong_source_and_missing_timestamp_are_not_fresh(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ecb-fx.json"
            path.write_text(json.dumps({
                "source": "some-other-provider",
                "fetched_at": datetime.now(UTC).isoformat(),
                "rates": {"USD": {"2024-01-02": 1.1}},
            }), encoding="utf-8")
            wrong = inspect_cache(path, max_age_seconds=3600,
                                  expected_source="ecb-exr")
            path.write_text(json.dumps({"source": "ecb-exr", "rates": {}}),
                            encoding="utf-8")
            undated = inspect_cache(path, max_age_seconds=3600,
                                    expected_source="ecb-exr")
        self.assertFalse(wrong["fresh"])
        self.assertEqual(wrong["status"], "source_mismatch")
        self.assertFalse(undated["fresh"])
        self.assertEqual(undated["status"], "undated")

    def test_sec_loaders_surface_stale_cache_and_keep_data_research_only(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "global"
            path.mkdir()
            old = (datetime.now(UTC) - timedelta(days=60)).isoformat()
            (path / "earnings.json").write_text(json.dumps({
                "source": "sec-edgar-8k-item-2.02", "fetched_at": old,
                "events": {"TEST": [{"date": "2024-01-02"}]},
            }), encoding="utf-8")
            (path / "fundamentals.json").write_text(json.dumps({
                "source": "sec-companyfacts-10-k", "fetched_at": old,
                "filings": [],
            }), encoding="utf-8")
            earnings = load_events(folder)
            fundamentals = load_fundamentals(folder)
        self.assertFalse(earnings["freshness"]["fresh"])
        self.assertEqual(earnings["freshness"]["status"], "stale")
        self.assertFalse(fundamentals["freshness"]["fresh"])
        self.assertEqual(fundamentals["freshness"]["status"], "stale")

    def test_ecb_refetches_old_fetched_at_even_after_touch(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "global" / "ecb-fx.json"
            path.parent.mkdir()
            path.write_text(json.dumps({
                "source": "ecb-exr",
                "fetched_at": "2020-01-01T00:00:00+00:00",
                "rates": {"USD": {"2019-12-31": 1.1}},
            }), encoding="utf-8")
            os.utime(path, None)
            calls = []
            ecb = EcbFx(folder, fetcher=lambda: calls.append(1) or CSV,
                        clock=time.time)
            status = ecb.refresh()
        self.assertEqual(len(calls), 1)
        self.assertEqual(status["state"], "ready")
        self.assertTrue(status["fresh"])
        self.assertFalse(status["stale"])


if __name__ == "__main__":
    unittest.main()
