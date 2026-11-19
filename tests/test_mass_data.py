import hashlib
import io
import json
import unittest
from datetime import UTC, date, datetime
from urllib.parse import parse_qs, urlsplit
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZipFile

from mass_data import ARCHIVE, ARCHIVE_INDEX, EXCHANGE_INFO, discover_plans, fetch_market
from market import BITSTAMP_MARKETS, BITVAVO_MARKETS
from model_data import DAY, fingerprint
from research_staging import ResearchCancelled


def instrument(base, *, quote="EUR", status="TRADING", spot=True):
    return {
        "symbol": base + quote, "baseAsset": base, "quoteAsset": quote,
        "status": status, "isSpotTradingAllowed": spot,
        "filters": [{"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                    {"filterType": "NOTIONAL", "minNotional": "5"}],
    }


def archive_key(period, symbol, code):
    return f"data/spot/{period}/klines/{symbol}/1d/{symbol}-1d-{code}.zip"


def stamp(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp())


def archive_zip(key, *days):
    output = io.BytesIO()
    with ZipFile(output, "w") as archive:
        rows = []
        for day in days:
            seconds = stamp(day)
            resolution = 1_000_000 if day >= "2025-01-01" else 1000
            rows.append(f"{seconds * resolution},12,13,11,12,6,"
                        f"{(seconds + DAY) * resolution - 1},72,5,4,48,0")
        archive.writestr(key.rsplit("/", 1)[-1].replace(".zip", ".csv"), "\n".join(rows) + "\n")
    return output.getvalue()


class PublicFixture:
    def __init__(self, instruments, files):
        self.metadata = json.dumps({"symbols": instruments, "serverTime": 1735948800000}).encode()
        self.files = files
        self.urls = []
        self.bad_checksum = set()
        self.page_size = None

    def __call__(self, url, *, max_bytes):
        self.urls.append(url)
        if url == EXCHANGE_INFO:
            return self.metadata
        if url.startswith(ARCHIVE_INDEX):
            query = parse_qs(urlsplit(url).query)
            prefix = query["prefix"][0]
            marker = query.get("start-after", [""])[0]
            limit = int(query["max-keys"][0])
            if self.page_size is not None:
                limit = min(limit, self.page_size)
            keys = sorted(key for key in self.files if key.startswith(prefix) and key > marker)
            offset = int(query.get("continuation-token", [0])[0])
            root = Element("ListBucketResult", xmlns="http://s3.amazonaws.com/doc/2006-03-01/")
            truncated = offset + limit < len(keys)
            SubElement(root, "IsTruncated").text = str(truncated).lower()
            if truncated:
                SubElement(root, "NextContinuationToken").text = str(offset + limit)
            for key in keys[offset:offset + limit]:
                SubElement(SubElement(root, "Contents"), "Key").text = key
            return tostring(root)
        if url.startswith(ARCHIVE + "/"):
            key = url.removeprefix(ARCHIVE + "/")
            if key.endswith(".CHECKSUM"):
                key = key.removesuffix(".CHECKSUM")
                digest = ("0" * 64 if key in self.bad_checksum
                          else hashlib.sha256(self.files[key]).hexdigest())
                return f"{digest}  {key.rsplit('/', 1)[-1]}\n".encode()
            return self.files[key]
        raise AssertionError(url)


class MassDataTests(unittest.TestCase):
    def test_discovers_only_explicit_eur_spot_and_reports_venue_coverage(self):
        btc = archive_key("daily", "BTCEUR", "2025-01-01")
        sxp = archive_key("monthly", "SXPEUR", "2020-09")
        source = PublicFixture([
            instrument("BTC"), instrument("SXP", status="BREAK"),
            instrument("FOO", quote="USDT"), instrument("BAR", spot=False), instrument("XYZ"),
        ], {btc: archive_zip(btc, "2025-01-01"), sxp: archive_zip(sxp, "2020-09-30")})
        result = discover_plans(
            include_historical=True, today="2025-01-03", fetch=source,
            catalog=[{"venue": "Kraken", "symbol": "BTC", "pair": "XBT/EUR"}],
        )
        self.assertEqual([plan.key for plan in result.plans], ["Binance:BTCEUR", "Binance:SXPEUR"])
        current, inactive = result.plans
        self.assertEqual(current.start, date(2025, 1, 1))
        self.assertEqual(current.end, date(2025, 1, 2))
        self.assertEqual(current.rules["min_quote"], "5.0")
        self.assertEqual(inactive.status, "BREAK")
        self.assertIsNone(inactive.rules)
        self.assertEqual(result.coverage["Binance"]["without_archive"], ["XYZEUR"])
        self.assertEqual(result.coverage["Kraken"]["status"], "catalog_only")
        self.assertEqual(result.coverage["Kraken"]["listed_markets"], 1)

    def test_shared_market_bars_mix_ms_and_us_and_verify_publisher_hashes(self):
        january = archive_key("daily", "BTCEUR", "2025-01-01")
        december = archive_key("monthly", "BTCEUR", "2024-12")
        december_daily = archive_key("daily", "BTCEUR", "2024-12-31")
        open_day = archive_key("daily", "BTCEUR", "2025-01-02")
        source = PublicFixture(
            [instrument("BTC")],
            {key: archive_zip(key, day) for key, day in [
                (december, "2024-12-31"), (december_daily, "2024-12-31"),
                (january, "2025-01-01"), (open_day, "2025-01-02"),
            ]},
        )
        source.page_size = 1
        plan, = discover_plans(symbols=["btc-eur"], today="2025-01-02", fetch=source).plans
        result = fetch_market(plan, start="2024-12-31", fetch=source)
        self.assertEqual([bar.start for bar in result.bars], [stamp("2024-12-31"), stamp("2025-01-01")])
        self.assertEqual(result.provenance["status"], "verified")
        self.assertEqual(result.provenance["observed_end"], "2025-01-02")
        self.assertEqual(result.provenance["missing_days"], 0)
        self.assertEqual(result.provenance["data_sha256"], fingerprint(result.bars))
        self.assertEqual([row["sha256"] for row in result.provenance["verified_archives"]],
                         [hashlib.sha256(source.files[key]).hexdigest() for key in (december, january)])
        self.assertEqual(source.urls.count(f"{ARCHIVE}/{december}"), 1)
        self.assertNotIn(f"{ARCHIVE}/{december_daily}", source.urls)
        self.assertNotIn(f"{ARCHIVE}/{open_day}", source.urls)

    def test_invalid_checksum_becomes_visible_gap_and_can_fall_back_to_daily(self):
        january = archive_key("monthly", "BTCEUR", "2025-01")
        daily = archive_key("daily", "BTCEUR", "2025-01-02")
        source = PublicFixture([instrument("BTC")], {
            january: archive_zip(january, "2025-01-01", "2025-01-02"),
            daily: archive_zip(daily, "2025-01-02"),
        })
        source.bad_checksum.add(january)
        plan, = discover_plans(today="2025-02-01", fetch=source).plans
        result = fetch_market(plan, start="2025-01-01", end="2025-01-03", fetch=source)
        self.assertEqual([bar.start for bar in result.bars], [stamp("2025-01-02")])
        self.assertEqual(result.provenance["missing_days"], 1)
        self.assertEqual(result.provenance["status"], "partial")
        self.assertEqual(result.provenance["archive_errors"][0]["error"], "checksum_mismatch")

    def test_cancelled_before_any_fetch(self):
        with self.assertRaises(ResearchCancelled):
            discover_plans(cancel=lambda: True, fetch=lambda *_args, **_kwargs: self.fail("made a request"))

    def test_bitvavo_only_explicit_eur_and_no_gap_fill_across_request_windows(self):
        listed = {"base": "BTC", "quote": "EUR", "market": "BTC-EUR", "status": "trading",
                  "minOrderInBaseAsset": "0.00001", "minOrderInQuoteAsset": "5.00",
                  "quantityDecimals": 8, "orderTypes": ["market", "limit"]}
        markets = [listed, dict(listed, base="ETH", market="ETH-USD", quote="USD")]
        calls, payloads = [], []
        sample = ("2020-12-29", "2020-12-31", "2024-12-31")

        def fetch(url, *, max_bytes):
            if url == BITVAVO_MARKETS:
                return json.dumps(markets).encode()
            self.assertEqual(urlsplit(url).path, "/v2/BTC-EUR/candles")
            query = parse_qs(urlsplit(url).query)
            start, end = int(query["start"][0]), int(query["end"][0])
            self.assertLessEqual(end - start, 1440 * DAY * 1000)
            self.assertEqual(query["interval"], ["1d"])
            self.assertEqual(query["limit"], ["1440"])
            calls.append((start, end))
            rows = [[stamp(day) * 1000, "100", "103", "99", "102", "5.5"]
                    for day in reversed(sample) if start <= stamp(day) * 1000 < end]
            raw = json.dumps(rows).encode()
            payloads.append(raw)
            return raw

        discovery = discover_plans(venues=("Bitvavo",), today="2025-01-01", fetch=fetch)
        plan, = discovery.plans
        self.assertEqual((plan.key, plan.pair, plan.status), ("Bitvavo:BTCEUR", "BTC-EUR", "trading"))
        self.assertEqual(plan.rules["min_quote"], 5)
        data = fetch_market(plan, start="2020-12-29", fetch=fetch)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][1], calls[1][0])
        self.assertEqual([bar.start for bar in data.bars], [stamp(day) for day in sample])
        self.assertEqual(data.provenance["missing_inside_observed_days"], 1461)
        self.assertEqual(data.provenance["verified_archives"], [])
        self.assertEqual([row["sha256"] for row in data.provenance["api_responses"]],
                         [hashlib.sha256(raw).hexdigest() for raw in payloads])

    def test_bitstamp_pages_use_last_closed_bucket_and_keep_source_gaps(self):
        listed = {"base_currency": "BTC", "counter_currency": "EUR", "market_symbol": "btceur",
                  "market_type": "SPOT", "base_decimals": 8, "minimum_order_value": "10.00",
                  "trading": "Enabled", "matching": "Enabled", "instant_and_market_orders": "Enabled"}
        markets = [listed, dict(listed, base_currency="ETH", market_symbol="etheur", market_type="PERPETUAL"),
                   dict(listed, base_currency="SOL", market_symbol="soleur", matching="Disabled")]
        start, end = stamp("2020-01-01"), stamp("2022-10-02")
        calls, payloads = [], []

        def row(t, volume="5"):
            return dict(timestamp=str(t), open="12", high="13", low="11", close="12", volume=volume)

        def fetch(url, *, max_bytes):
            if url == BITSTAMP_MARKETS:
                return json.dumps(markets).encode()
            self.assertEqual(urlsplit(url).path, "/api/v2/ohlc/btceur/")
            query = parse_qs(urlsplit(url).query)
            last, limit = int(query["end"][0]), int(query["limit"][0])
            self.assertEqual(query["step"], ["86400"])
            self.assertEqual(query["exclude_current_candle"], ["true"])
            self.assertNotIn("start", query)
            first = last - (limit - 1) * DAY
            calls.append((first, last + DAY, limit))
            rows = [row(t) for t in (start, start + 999 * DAY, end - DAY) if first <= t <= last]
            if first == start:
                rows.append(row(start + DAY, "0"))
            raw = json.dumps({"data": {"pair": "BTC/EUR", "ohlc": rows}}).encode()
            payloads.append(raw)
            return raw

        plans = discover_plans(venues=("Bitstamp",), today="2022-10-02", fetch=fetch).plans
        plan, = plans
        self.assertEqual((plan.key, plan.pair, plan.status), ("Bitstamp:BTCEUR", "btceur", "online"))
        self.assertEqual(plan.rules, {"min_base": 1e-8, "min_quote": 10.0, "step": 1e-8})
        data = fetch_market(plan, start="2020-01-01", fetch=fetch)
        self.assertEqual(calls, [(start, start + 1000 * DAY, 1000), (start + 1000 * DAY, end, 5)])
        self.assertEqual([bar.start for bar in data.bars], [start, start + 999 * DAY, end - DAY])
        self.assertEqual(data.provenance["missing_inside_observed_days"], 1002)
        self.assertEqual(data.provenance["api_responses"][0]["rejected_rows"], 1)
        self.assertEqual([row["sha256"] for row in data.provenance["api_responses"]],
                         [hashlib.sha256(raw).hexdigest() for raw in payloads])
