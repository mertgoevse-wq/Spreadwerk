import unittest

import local_ai


class LocalAITest(unittest.TestCase):
    def test_recommendation_is_laptop_sized_and_non_thinking(self):
        choice = local_ai.recommend_model(16, cores=12)
        self.assertEqual(choice["model"], "qwen3:4b-instruct-2507-q4_K_M")
        self.assertEqual(choice["quantization"], "Q4_K_M")
        self.assertIn("instruct", choice["model"])
        self.assertLessEqual(choice["context_tokens"], 4096)
        self.assertTrue(choice["paper_only"])

    def test_recommendation_scales_with_ram(self):
        self.assertNotEqual(local_ai.recommend_model(8)["model"], local_ai.recommend_model(64, cores=16)["model"])

    def test_plan_validation_closes_the_schema(self):
        plan = local_ai.validate_plan({
            "focus": "risk",
            "summary_de": "  Drawdown   prüfen ",
            "risk_note": "Kill-Linie beachten",
            "roles": [{"name": "risk", "instruction": "Prüfe die Kill-Linie."},
                      {"name": "risk", "instruction": "doppelt"},
                      {"name": "unbekannt", "instruction": "x"}],
        })
        self.assertEqual(plan["focus"], "risk")
        self.assertEqual(plan["summary_de"], "Drawdown prüfen")
        self.assertEqual(len(plan["roles"]), 1)
        self.assertFalse(plan["order_permission"])
        self.assertTrue(plan["paper_only"])

    def test_invalid_plan_is_rejected(self):
        for bad in ({"focus": "buy", "roles": [{"name": "risk", "instruction": "x"}]},
                    {"focus": "risk", "roles": []},
                    {"focus": "risk", "roles": [{"name": "hacker", "instruction": "x"}]}):
            with self.subTest(bad=bad), self.assertRaises(local_ai.LocalAIError):
                local_ai.validate_plan(bad)


if __name__ == "__main__":
    unittest.main()
