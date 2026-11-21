from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from earnings_tone import (evaluate_call, load_transcripts, review, score_text)
from model_features import Bar

START = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp())


def bars(count=160):
    out, price = [], 100.0
    for index in range(count):
        opening = price
        close = price * (1 + (0.002 if index % 2 else -0.001))
        out.append(Bar(START + index * 86_400, START + (index + 1) * 86_400,
                       opening, max(opening, close) * 1.001,
                       min(opening, close) * 0.999, close, 1_000))
        price = close
    return out


def stamp(index, hour=12):
    return (datetime(2024, 1, 1, tzinfo=UTC)
            + timedelta(days=index, hours=hour)).isoformat()


class FakeWorld:
    def series(self, symbol):
        return bars()


class ToneTests(unittest.TestCase):
    def test_positive_tone_and_guidance_are_separate_features(self):
        scored = score_text("Record growth and strong demand; we raised guidance "
                            "and are confident.")
        self.assertGreater(scored["tone"], 0)
        self.assertGreater(scored["guidance"], 0)
        self.assertEqual(scored["model"], "transparent-lexicon")

    def test_negative_tone_and_cut_guidance_are_detected(self):
        scored = score_text("Weak demand and declining margins; we cut guidance "
                            "and see headwinds.")
        self.assertLess(scored["tone"], 0)
        self.assertLess(scored["guidance"], 0)

    def test_missing_or_naive_availability_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "global"
            path.mkdir()
            (path / "transcripts.json").write_text(json.dumps({
                "transcripts": [
                    {"symbol": "TEST", "call_date": "2024-01-03T12:00:00",
                     "available_at": "2024-01-03T13:00:00", "text": "growth"},
                    {"symbol": "TEST", "call_date": "2024-01-03T12:00:00+00:00",
                     "available_at": "2024-01-03T11:00:00+00:00", "text": "growth"},
                ]}), encoding="utf-8")
            loaded = load_transcripts(folder)
        self.assertFalse(loaded["present"])
        self.assertEqual(len(loaded["errors"]), 2)

    def test_entry_is_after_available_at_not_the_call_date(self):
        rows = [{"symbol": "TEST", "available_at": datetime(2024, 1, 31, 22,
                                                             tzinfo=UTC),
                 "tone": 0.2, "guidance": 0.0}]
        measured = evaluate_call(rows[0], bars(), bars())
        self.assertIsNotNone(measured)
        self.assertEqual(measured["entry_index"], 31)
        self.assertEqual(measured["exit_index"], 51)

    def test_missing_transcripts_is_named(self):
        with tempfile.TemporaryDirectory() as folder:
            result = review(folder, {"TEST": (bars(), {})}, FakeWorld())
        self.assertEqual(result["status"], "insufficient_data")
        self.assertFalse(result["promotion_allowed"])

    def test_review_uses_only_available_transcripts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "global"
            path.mkdir()
            calls = []
            for index in range(2, 20, 2):
                calls.append({
                    "symbol": "TEST", "call_date": stamp(index, 1),
                    "available_at": stamp(index, 3),
                    "text": ("Record growth and strong demand. We raised guidance."
                             if index % 4 == 0 else
                             "Weak demand and declining margins. We cut guidance."),
                })
            (path / "transcripts.json").write_text(json.dumps({
                "source": "test", "transcripts": calls}), encoding="utf-8")
            result = review(folder, {"TEST": (bars(), {})}, FakeWorld())
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["promotion_allowed"])
        self.assertTrue(result["gates"]["tone_measured"])
        self.assertTrue(all(row["entry_index"] > 0 for row in result["rows"]))


if __name__ == "__main__":
    unittest.main()
