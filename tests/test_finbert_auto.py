"""FinBERT learns from mature price-reaction labels, not from its own scores."""
import tempfile
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from model_services import ModelServices
from news_feed import Headline, NewsScore

from tests.test_news_labels import Score, Story


class FinBertAutoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.service = ModelServices(Path(self.temp.name))

    @staticmethod
    def labels(count):
        return [{"text": f"Bitcoin headline {index}", "label": "positive",
                 "label_source": "price_reaction", "published_at": "2026-11-19T20:00:00+00:00",
                 "available_at": f"2026-11-19T20:{index % 60:02d}:00+00:00",
                 "return_bps": 30.0} for index in range(count)]

    def test_scores_are_scheduled_and_resolved_with_real_prices(self):
        stories = [Story()]
        scores = [NewsScore("a" * 64, "Reuters", 1000.0, 1010.0, ("BTC",), 0.8, 0.95)]
        self.service.last_prices = {"BTC": 100.0}
        self.service.price_seen = {"BTC": 1010.0}
        self.service._schedule_reactions(stories, scores, 1010.0)
        self.assertEqual(len(self.service._pending_reactions), 1)
        self.service._resolve_reactions(1010.0 + 29 * 60)
        self.assertEqual(len(self.service._reaction_labels), 0)
        self.service.last_prices = {"BTC": 100.5}
        self.service.price_seen = {"BTC": 1010.0 + 30 * 60}
        self.service._resolve_reactions(1010.0 + 30 * 60)
        self.assertEqual(len(self.service._reaction_labels), 1)
        self.assertEqual(self.service._reaction_labels[0]["label"], "positive")

    def test_thirty_reaction_labels_start_one_finetune_even_while_training(self):
        self.service._reaction_labels = self.labels(30)
        self.service.train_proc = object()
        with patch.object(self.service, "request_finbert_finetune", return_value=True) as request:
            self.assertTrue(self.service._maybe_finetune_finbert())
            self.assertFalse(self.service._maybe_finetune_finbert())
        request.assert_called_once()

    def test_interval_blocks_repeated_finetunes(self):
        self.service._reaction_labels = self.labels(30)
        self.service._finbert_tune["attempt"] = 10**12
        with patch.object(self.service, "request_finbert_finetune", return_value=True) as request:
            self.assertFalse(self.service._maybe_finetune_finbert())
        request.assert_not_called()

    def test_inadequate_label_corpus_keeps_news_loop_available(self):
        self.service._reaction_labels = self.labels(30)
        self.assertFalse(self.service._maybe_finetune_finbert())
        self.assertEqual(self.service._finbert_tune["attempt"], 0)
        self.assertIn("Trainingsklassen", self.service.news_view["tune_waiting_reason"])

    def test_rejected_automatic_candidate_preserves_active_model(self):
        current = self.service.output / "finbert-local"
        current.mkdir(parents=True)
        (current / "validation.json").write_text('{"incumbent":true}', encoding="utf-8")

        def fake_worker(*args, **kwargs):
            candidate = args[args.index("--output") + 1]
            candidate.mkdir()
            return SimpleNamespace(communicate=lambda **kw: ('{"beats_baselines":false}', ""),
                                   returncode=0, poll=lambda: 0)

        with patch.object(self.service, "_spawn", side_effect=fake_worker):
            self.service._finbert_finetune([], reaction_count=2030)
        self.assertTrue(json.loads((current / "validation.json").read_text())["incumbent"])
        self.assertEqual(self.service._finbert_tune["tuned"], 2030)
        self.assertFalse(self.service.sentiment["manifest"]["promoted"])


class LocalModelTests(unittest.TestCase):
    def test_local_finbert_is_used_once_validation_exists(self):
        with tempfile.TemporaryDirectory() as folder:
            service = ModelServices(Path(folder))
            model = service.output / "finbert-local"
            model.mkdir(parents=True)
            (model / "validation.json").write_text("{}", encoding="utf-8")
            child = type("Child", (), {"communicate": lambda self, *a, **k: ('{"score":0}', ""),
                                       "returncode": 0, "poll": lambda self: 0})()
            with patch.object(service, "_spawn", return_value=child) as spawn:
                service._sentiment("Bitcoin rises")
            args = spawn.call_args.args
            self.assertIn("--model", args)
            self.assertIn(model, args)


if __name__ == "__main__":
    unittest.main()
