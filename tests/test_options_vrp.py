from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from model_features import Bar
from options_vrp import features, parse_snapshot, review

START = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp())


def bars(count=140):
    out, price = [], 100.0
    for index in range(count):
        opening = price
        close = price * (1 + (0.004 if index % 3 else -0.003))
        out.append(Bar(START + index * 86_400, START + (index + 1) * 86_400,
                       opening, max(opening, close) * 1.001,
                       min(opening, close) * 0.999, close, 1_000))
        price = close
    return out


def day(index):
    return datetime.fromtimestamp(START + index * 86_400, UTC).date().isoformat()


def snapshot(index, skew=0.10):
    return {
        "date": day(index), "symbol": "TEST", "spot": 100.0,
        "expiry": day(index + 30),
        "contracts": [
            {"type": "put", "strike": 90, "iv": 0.25 + skew, "delta": -0.25,
             "bid": 1.0, "ask": 1.1},
            {"type": "call", "strike": 110, "iv": 0.25, "delta": 0.25,
             "bid": 1.0, "ask": 1.1},
            {"type": "put", "strike": 100, "iv": 0.25, "delta": -0.50,
             "bid": 2.0, "ask": 2.1},
            {"type": "call", "strike": 100, "iv": 0.25, "delta": 0.50,
             "bid": 2.0, "ask": 2.1},
        ],
    }


class OptionsTests(unittest.TestCase):
    def test_parser_rejects_incomplete_or_expired_snapshots(self):
        self.assertIsNotNone(parse_snapshot(snapshot(30)))
        broken = snapshot(30)
        broken["expiry"] = broken["date"]
        self.assertIsNone(parse_snapshot(broken))
        broken = snapshot(30)
        broken["contracts"] = broken["contracts"][:1]
        self.assertIsNone(parse_snapshot(broken))

    def test_skew_is_put_iv_minus_call_iv_and_forward_is_not_lookahead(self):
        row = features(parse_snapshot(snapshot(50)), bars())
        self.assertIsNotNone(row)
        self.assertGreater(row["skew_25d"], 0)
        self.assertEqual(row["skew_25d"], 0.1)
        self.assertTrue(row["forward_return"] == row["forward_return"])
        # A changed future bar must not change the features at the snapshot
        # date; only the forward return is allowed to differ.
        changed = bars()
        tail = changed[71]
        changed[71] = Bar(tail.start, tail.end, tail.open * 2, tail.high * 2,
                          tail.low * 2, tail.close * 2, tail.volume)
        other = features(parse_snapshot(snapshot(50)), changed)
        self.assertEqual(row["skew_25d"], other["skew_25d"])
        self.assertEqual(row["vrp"], other["vrp"])
        self.assertNotEqual(row["forward_return"], other["forward_return"])

    def test_missing_chain_is_named_as_insufficient_data(self):
        with tempfile.TemporaryDirectory() as folder:
            result = review(folder, {"TEST": (bars(), {})})
        self.assertEqual(result["status"], "insufficient_data")
        self.assertFalse(result["promotion_allowed"])
        self.assertFalse(result["gates"]["data_present"])

    def test_malformed_chain_is_not_silently_used(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "global"
            path.mkdir()
            (path / "options.json").write_text(json.dumps({
                "source": "test",
                "snapshots": [{"date": "bad", "symbol": "TEST"}],
            }), encoding="utf-8")
            result = review(folder, {"TEST": (bars(), {})})
        self.assertEqual(result["status"], "insufficient_data")
        self.assertIn("snapshot-0", result["errors"])


if __name__ == "__main__":
    unittest.main()
