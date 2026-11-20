import tempfile
import unittest
from pathlib import Path

from bot_inventory import BOTS, apply_training_status, artifact_digest, inventory


class BotInventoryTest(unittest.TestCase):
    def test_every_bot_states_its_adaptation_kind(self):
        allowed = {"weights", "prompt_adapter", "parameter_search", "online_calibration", "fixed_rules"}
        for bot in BOTS:
            with self.subTest(bot=bot["key"]):
                self.assertIn(bot["kind"], allowed)
                self.assertTrue(bot["reason"])
                self.assertTrue((Path(__file__).resolve().parent.parent / bot["module"]).is_file())
                self.assertEqual(bot["trainable"], bot["kind"] in {
                    "weights", "prompt_adapter", "parameter_search"})

    def test_suite_steps_are_unique_and_named(self):
        steps = [bot["step"] for bot in BOTS if bot["step"]]
        self.assertEqual(len(steps), len(set(steps)))
        self.assertEqual(set(steps), {"finbert", "lightgbm", "lstm", "ppo", "orderbook", "qwen"})

    def test_inventory_reports_missing_and_existing_artifacts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "models").mkdir()
            (root / "models" / "crypto_daily.json").write_text("{}", encoding="utf-8")
            rows = inventory(root)
        by_key = {row["key"]: row for row in rows["bots"]}
        self.assertTrue(by_key["lightgbm"]["artifact_exists"])
        self.assertEqual(len(by_key["lightgbm"]["artifact_hash"]), 16)
        self.assertFalse(by_key["ppo"]["artifact_exists"])
        self.assertIsNone(by_key["ppo"]["artifact_hash"])
        self.assertEqual(rows["counts"]["fixed_rules"], 4)

    def test_training_status_is_copied_only_onto_trained_bots(self):
        state = {"bots": inventory("data-nonexistent")["bots"]}
        rows = apply_training_status(state, {"lightgbm": "trained"})
        by_key = {row["key"]: row for row in rows}
        self.assertEqual(by_key["lightgbm"]["training_status"], "trained")
        self.assertEqual(by_key["lstm"]["training_status"], "not_run")
        self.assertEqual(by_key["paper_live"]["training_status"], "not_in_suite")

    def test_directory_digest_is_stable(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "validation.json").write_text("{}", encoding="utf-8")
            first = artifact_digest(root)
            second = artifact_digest(root)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 16)


if __name__ == "__main__":
    unittest.main()
