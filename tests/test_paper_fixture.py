from unittest import TestCase

from paper_fixture import run_fixture


class PaperFixtureTests(TestCase):
    def test_profitable_and_unprofitable_execution_are_separate(self):
        result = run_fixture()
        self.assertTrue(result["ok"])
        self.assertTrue(result["synthetic"])
        self.assertGreaterEqual(result["profitable_routes"], 1)
        self.assertEqual(result["tight_routes"], 0)
        self.assertGreaterEqual(result["fills"], 1)
        self.assertGreaterEqual(result["trades"], 1)
        self.assertEqual(result["tight_trades"], 0)
        self.assertIn("keine Strategieevidenz", result["note"])
