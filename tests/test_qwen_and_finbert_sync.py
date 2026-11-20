from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import app as app_module
from finbert_provider_sync import collect_provider_headlines, enrich_reaction_corpus_via_provider
from provider_registry import ProviderRegistry
from qwen_trainer import ADAPTED_QWEN_MODEL, bind_ollama_qwen_profile, collect_local_corpus, train_local_qwen
from sentiment_worker import validate_finbert_corpus


class QwenAndFinbertSyncTests(unittest.TestCase):
    def test_collect_local_corpus_and_offline_qwen_training(self):
        with TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            models_dir = data_dir / "models"
            models_dir.mkdir(parents=True, exist_ok=True)

            # Seed sample local artifacts
            (models_dir / "finbert-reaction-labels.jsonl").write_text(
                json.dumps(
                    {
                        "text": "Bitcoin spot ETF inflows climb in European session",
                        "label": "positive",
                        "label_source": "price_reaction",
                        "symbol": "BTC",
                        "published_at": "2026-11-19T10:00:00+00:00",
                        "available_at": "2026-11-19T10:01:00+00:00",
                        "return_bps": 45.2,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            (models_dir / "live_labels.jsonl").write_text(
                json.dumps(
                    {
                        "ts": 1795113655,
                        "horizon": 300,
                        "label": "BUY",
                        "entry_price": 57000.0,
                        "exit_price": 57200.0,
                        "features": [0.0002, 0.0001, 0.0, 0.0, 0.0, 0.0001, 0.62],
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            corpus = collect_local_corpus(data_dir)
            self.assertGreaterEqual(corpus["total_examples"], 16)
            self.assertGreater(corpus["train_examples_count"], 0)
            self.assertGreater(corpus["holdout_examples_count"], 0)
            self.assertTrue((models_dir / "qwen_offline_corpus.jsonl").is_file())

            with (
                patch("qwen_trainer.ensure_running", return_value=True),
                patch("qwen_trainer.models", return_value=["qwen3:4b-instruct-2507-q4_K_M"]),
                patch(
                    "qwen_trainer._create_ollama_adapted_model",
                    return_value={
                        "ok": True,
                        "status": "success",
                        "target_model": ADAPTED_QWEN_MODEL,
                        "base_model": "qwen3:4b-instruct-2507-q4_K_M",
                        "latency_ms": 12.5,
                        "few_shot_messages": 8,
                    },
                ),
            ):
                report = train_local_qwen(data_dir, role="fast_decision", run_probe=False)

            self.assertEqual(report["status"], "ready")
            self.assertTrue(report["offline_mode"])
            self.assertEqual(report["base_model"], "qwen3:4b-instruct-2507-q4_K_M")
            self.assertEqual(report["adapted_model"], ADAPTED_QWEN_MODEL)
            self.assertEqual(report["assigned_role"], "fast_decision")
            self.assertTrue((models_dir / "qwen_training_report.json").is_file())
            self.assertTrue((models_dir / "qwen_local_adapter.json").is_file())

            registry = ProviderRegistry(data_dir)
            snap = registry.snapshot()
            fast_id = snap["roles"].get("fast_decision")
            self.assertIsNotNone(fast_id)
            ollama_prof = next(p for p in snap["profiles"] if p["id"] == fast_id)
            self.assertEqual(ollama_prof["preset"], "ollama")
            self.assertEqual(ollama_prof["model"], ADAPTED_QWEN_MODEL)

    def test_finbert_provider_headlines_and_causal_reaction_enrichment(self):
        with TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            bind_ollama_qwen_profile(data_dir, role="fast_decision")

            mock_reply = json.dumps(
                [
                    {
                        "title": "Bitcoin rises above euro resistance as institutional ETF volume expands",
                        "symbols": ["BTC"],
                    },
                    {
                        "title": "Ethereum Layer-2 activity reaches record weekly settlement throughput",
                        "symbols": ["ETH"],
                    },
                ]
            )
            with patch("finbert_provider_sync.chat_completion", return_value=mock_reply):
                stories, statuses = collect_provider_headlines(
                    data_dir,
                    now=1795180000.0,
                    last_prices={"BTC": 57500.0, "ETH": 2960.0},
                )
            self.assertEqual(len(stories), 2)
            self.assertIn("BTC", stories[0].symbols)
            self.assertTrue(any(v == "ok" for v in statuses.values()))

            with patch("finbert_provider_sync.chat_completion", return_value="[]"):
                enrichment = enrich_reaction_corpus_via_provider(data_dir, min_labels=36, use_provider=False)
            self.assertEqual(enrichment["status"], "ready")
            self.assertGreaterEqual(enrichment["total_count"], 36)
            validated, split = validate_finbert_corpus(enrichment["items"])
            self.assertGreaterEqual(len(validated), 36)
            self.assertGreaterEqual(split["train"], 20)
            self.assertGreaterEqual(split["test"], 6)

    def test_app_endpoints_and_ui_elements_for_offline_qwen_and_finbert(self):
        html = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="qwen-train-button"', html)
        self.assertIn('id="finbert-train-button"', html)
        self.assertIn('data-model="qwen"', html)

        with TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            application = app_module.Application(data_dir, {}, running=False)
            try:
                with patch.object(application.models, "request_qwen_training", return_value=True) as mock_qwen:
                    status, payload = application.command(
                        "/api/strategy/qwen",
                        {"role": "fast_decision", "probe": False},
                    )
                self.assertEqual(status, 202)
                self.assertTrue(payload["ok"])
                mock_qwen.assert_called_once()

                with patch.object(
                    application.models,
                    "request_finbert_provider_training",
                    return_value={"started": True, "enrichment": {"total_count": 36}},
                ) as mock_fb:
                    status_fb, payload_fb = application.command(
                        "/api/sentiment/train",
                        {"use_provider": True},
                    )
                self.assertEqual(status_fb, 202)
                self.assertTrue(payload_fb["ok"])
                mock_fb.assert_called_once()
            finally:
                application.stop()


if __name__ == "__main__":
    unittest.main()
