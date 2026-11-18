import tempfile
import unittest
from pathlib import Path
from paper import PaperAccount

class PaperTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.account = PaperAccount(Path(self.tmp.name) / 'paper.db')
    def tearDown(self):
        self.tmp.cleanup()
    def test_buy_and_sell_include_fees_and_persist(self):
        self.account.buy('BTC', 100, 50000)
        state = PaperAccount(self.account.path).snapshot({'BTC': 50000})
        self.assertAlmostEqual(state['cash_eur'], 9900)
        self.assertAlmostEqual(state['positions'][0]['quantity'], 99.9 / 50000)
        self.account.sell('BTC', 50000)
        self.assertAlmostEqual(self.account.snapshot({})['cash_eur'], 9999.8001)
    def test_invalid_or_excess_order_rejected(self):
        for amount in (0, -1, float('nan'), 10001):
            with self.assertRaises(ValueError): self.account.buy('BTC', amount, 50000)
        with self.assertRaises(ValueError): self.account.sell('BTC', 50000)
