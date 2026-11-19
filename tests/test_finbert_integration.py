"""Opt-in integration test for the detached FinBERT fine-tune and local scoring.

Run with the ML environment:
  SPREADWERK_FINBERT_INTEGRATION=1 python -m unittest tests.test_finbert_integration

It is skipped in the normal suite because it loads the cached transformer and
performs a real CPU training run.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "sentiment_worker.py"
ENV_PYTHON = ROOT / ".venv-ml" / "Scripts" / "python.exe"
LOCK = ROOT / "data" / "research.lock"

TEXTS = [
    ("Bitcoin ETF inflows accelerate as institutional demand returns", "positive"),
    ("Exchange hack drains customer wallets and halts withdrawals", "negative"),
    ("Regulators publish long-awaited stablecoin consultation", "neutral"),
    ("Ethereum upgrade ships ahead of schedule with lower fees", "positive"),
    ("Miner bankruptcy filing exposes heavy debt load", "negative"),
    ("Quarterly report confirms the network had no outages", "neutral"),
    ("Large bank expands custody service for digital assets", "positive"),
    ("Token issuer misses a scheduled payment to creditors", "negative"),
    ("Developers release the planned protocol specification", "neutral"),
    ("Record trading volume lifts exchange revenue", "positive"),
    ("Fraud investigation targets a prominent crypto lender", "negative"),
    ("The foundation appoints a new treasury committee", "neutral"),
    ("Retail adoption grows after a simpler wallet release", "positive"),
    ("Liquidity crunch forces a market maker to cut services", "negative"),
    ("Annual conference announces the next governance vote", "neutral"),
    ("Partnership adds a regulated euro on-ramp", "positive"),
    ("Security audit finds a critical contract flaw", "negative"),
    ("Committee publishes minutes from its monthly meeting", "neutral"),
    ("Payment processor reports stronger crypto settlement demand", "positive"),
    ("Class action alleges misleading yield disclosures", "negative"),
    ("The network activates a routine software maintenance window", "neutral"),
    ("Fund manager adds the asset to a model portfolio", "positive"),
    ("Outage delays withdrawals for several hours", "negative"),
    ("A new research note reviews on-chain activity", "neutral"),
    ("Custody client wins a major institutional mandate", "positive"),
    ("Exchange delists a token after a compliance review", "negative"),
    ("The association publishes its quarterly membership list", "neutral"),
    ("Settlement volume reaches a new monthly high", "positive"),
    ("Hackers exploit a bridge and move stolen funds", "negative"),
    ("A scheduled upgrade changes the default fee parameter", "neutral"),
    ("Issuer buys back tokens after stronger cash flow", "positive"),
    ("Creditor committee rejects the proposed restructuring", "negative"),
    ("Validators approve the routine parameter update", "neutral"),
    ("Broker launches recurring purchases for retail clients", "positive"),
    ("Trading venue faces a penalty over reporting failures", "negative"),
]


@unittest.skipUnless(os.environ.get("SPREADWERK_FINBERT_INTEGRATION") == "1",
                     "set SPREADWERK_FINBERT_INTEGRATION=1 for the real CPU integration run")
class FinbertIntegration(unittest.TestCase):
    def test_finetune_then_live_batch_uses_local_model_without_archive_lock(self):
        if not ENV_PYTHON.is_file():
            self.skipTest("ML virtual environment not installed")
        self.assertEqual(ENV_PYTHON, Path(sys.executable) if Path(sys.executable).name == "python.exe" else ENV_PYTHON)
        lock_before = LOCK.stat().st_mtime_ns if LOCK.exists() else None
        with tempfile.TemporaryDirectory(prefix="finbert-integration-", dir=ROOT / "data") as folder:
            folder = Path(folder)
            source = folder / "reaction-corpus.jsonl"
            model = folder / "finbert-local"
            rows = []
            for index, (text, label) in enumerate(TEXTS):
                stamp = f"2026-01-{1 + index % 20:02d}T12:00:00+00:00"
                rows.append({"text": text, "label": label,
                             "published_at": stamp, "available_at": stamp})
            source.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
            trained = subprocess.run(
                [str(ENV_PYTHON), str(WORKER), "--fine-tune", "--input", str(source),
                 "--output", str(model)],
                cwd=ROOT, capture_output=True, text=True, timeout=600,
            )
            self.assertEqual(trained.returncode, 0, trained.stderr[-1000:])
            manifest = json.loads((model / "validation.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(manifest["train"], 20)
            self.assertGreaterEqual(manifest["test"], 6)
            self.assertGreaterEqual(manifest["time_split_accuracy"], 0.0)
            scored = subprocess.run(
                [str(ENV_PYTHON), str(WORKER), "--live-batch", "--model", str(model)],
                cwd=ROOT, input=json.dumps([{"text": "Regulated custody demand grows",
                                              "published_at": "2026-02-01T12:00:00+00:00"}]) + "\n",
                capture_output=True, text=True, timeout=180,
            )
            self.assertEqual(scored.returncode, 0, scored.stderr[-1000:])
            result = json.loads(scored.stdout)
            self.assertEqual(result["status"], "complete")
            self.assertEqual(Path(result["model"]), model)
            self.assertEqual(len(result["scores"]), 1)
        lock_after = LOCK.stat().st_mtime_ns if LOCK.exists() else None
        self.assertEqual(lock_before, lock_after)


if __name__ == "__main__":
    unittest.main()
