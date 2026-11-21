from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ecb_fx import EcbFx, parse_csv
from execution_reality import FxConverter
from model_features import Bar

START = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp())

CSV = """KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE
EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2024-01-01,1.10
EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2024-01-02,1.20
EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2024-01-05,1.30
EXR.D.JPY.EUR.SP00.A,D,JPY,EUR,SP00,A,2024-01-02,150.0
EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2024-01-03,not-a-number
EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2024-01-04,-1.0
"""


def days(count, start=START):
    return [start + index * 86_400 for index in range(count)]


class ParseTests(unittest.TestCase):
    def test_parse_keeps_valid_reference_rates_only(self):
        rates = parse_csv(CSV)
        self.assertEqual(sorted(rates), ["JPY", "USD"])
        self.assertEqual(rates["USD"]["2024-01-02"], 1.20)
        self.assertNotIn("2024-01-03", rates["USD"])
        self.assertNotIn("2024-01-04", rates["USD"])

    def test_parse_rejects_a_payload_without_dates(self):
        with self.assertRaises(ValueError):
            parse_csv("nothing here")


class RateLookupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ecb = EcbFx(self.temp.name, fetcher=lambda: CSV)
        self.assertEqual(self.ecb.refresh()["state"], "ready")

    def test_same_day_rate_is_never_used(self):
        moment = int(datetime(2024, 1, 2, tzinfo=UTC).timestamp())
        found = self.ecb.rate_before("USD", moment)
        self.assertIsNotNone(found)
        rate, day, age = found
        self.assertEqual(rate, 1.10)
        self.assertEqual(day, "2024-01-01")
        self.assertEqual(age, 1)

    def test_a_rate_older_than_five_days_is_missing(self):
        moment = int(datetime(2024, 1, 11, tzinfo=UTC).timestamp())
        self.assertIsNone(self.ecb.rate_before("USD", moment))

    def test_a_five_day_target_holiday_gap_is_allowed(self):
        moment = int(datetime(2024, 1, 10, tzinfo=UTC).timestamp())
        found = self.ecb.rate_before("USD", moment)
        self.assertEqual(found[1], "2024-01-05")
        self.assertEqual(found[2], 5)

    def test_weekend_uses_the_previous_business_day(self):
        saturday = int(datetime(2024, 1, 6, tzinfo=UTC).timestamp())
        found = self.ecb.rate_before("USD", saturday)
        self.assertEqual(found[1], "2024-01-05")
        self.assertEqual(found[2], 1)

    def test_first_available_day_has_no_earlier_rate(self):
        moment = int(datetime(2024, 1, 1, tzinfo=UTC).timestamp())
        self.assertIsNone(self.ecb.rate_before("USD", moment))

    def test_status_names_the_source_and_is_not_tradable(self):
        status = self.ecb.status()
        self.assertEqual(status["source"], "ecb-exr")
        self.assertIn("keine handelbaren", status["note"])


class ConverterWiringTests(unittest.TestCase):
    def test_converter_prefers_ecb_and_labels_the_source(self):
        rates = {"USD": {"2024-01-01": 2.0, "2024-01-02": 2.5}}
        fake = type("FakeEcb", (), {"load": lambda self: {"rates": rates}})()
        asset = [Bar(START + 86_400, START + 2 * 86_400, 100, 101, 99, 100, 1_000)]
        converter = FxConverter(lambda symbol: [], ecb=fake)
        converted = converter.convert(asset, "USD", "Aktien USA")
        self.assertIsNotNone(converted)
        self.assertEqual(converted[0].close, 50.0)
        self.assertEqual(converter.provenance()["USD"], "ecb")

    def test_converter_falls_back_to_yahoo_when_ecb_has_no_usd(self):
        fake = type("FakeEcb", (), {"load": lambda self: {"rates": {}}})()
        fx = [Bar(START, START + 86_400, 2.0, 2.0, 2.0, 2.0, 0)]
        asset = [Bar(START + 86_400, START + 2 * 86_400, 100, 101, 99, 100, 1_000)]
        converter = FxConverter(lambda symbol: fx, ecb=fake)
        converted = converter.convert(asset, "USD", "Aktien USA")
        self.assertEqual(converted[0].close, 50.0)
        self.assertEqual(converter.provenance()["USD"], "yahoo")

    def test_same_day_ecb_rate_cannot_convert_a_bar(self):
        rates = {"USD": {"2024-01-02": 2.0}}
        fake = type("FakeEcb", (), {"load": lambda self: {"rates": rates}})()
        asset = [Bar(START + 86_400, START + 2 * 86_400, 100, 101, 99, 100, 1_000)]
        converter = FxConverter(lambda symbol: [], ecb=fake)
        self.assertIsNone(converter.convert(asset, "USD", "Aktien USA"))


if __name__ == "__main__":
    unittest.main()
