"""FinBERT live-label collection and automatic fine-tuning trigger."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from model_services import ModelServices
from news_feed import Headline, NewsScore


class FinBertAutoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.service = ModelServices(Path(self.temp.name))

    @staticmethod
    def rows(count, confidence=0.95):
        stories, scores = [], []
        for index in range(count):
            digest = f"{index:064x}"
            stories.append(Headline(digest, "Reuters", f"Bitcoin market headline {index}",
                                    1000.0 + index, ("BTC",)))
            scores.append(NewsScore(digest, "Reuters", 1000.0 + index, 1000.0 + index,
                                    ("BTC",), 0.5, confidence))
        return stories, scores

    def test_only_confident_labels_are_persisted_and_deduplicated(self):
        stories, scores = self.rows(4)
        self.service._remember_finbert_labels(stories, scores[:2] + scores[2:])
        self.assertEqual(len(self.service._finbert_labels), 4)
        self.assertEqual(self.service._remember_finbert_labels(stories, scores), 0)
        stories, scores = self.rows(4, confidence=0.5)
        self.assertEqual(self.service._remember_finbert_labels(stories, scores), 0)

    def test_thirty_new_labels_start_one_finetune(self):
        stories, scores = self.rows(30)
        self.service._remember_finbert_labels(stories, scores)
        with patch.object(self.service, "request_finbert_finetune", return_value=True) as request:
            self.assertTrue(self.service._maybe_finetune_finbert())
            self.assertTrue(self.service._maybe_finetune_finbert() is False)
        request.assert_called_once()

    def test_interval_blocks_repeated_finetunes(self):
        stories, scores = self.rows(30)
        self.service._remember_finbert_labels(stories, scores)
        self.service._finbert_tune["attempt"] = 10**12
        with patch.object(self.service, "request_finbert_finetune", return_value=True) as request:
            self.assertFalse(self.service._maybe_finetune_finbert())
        request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
