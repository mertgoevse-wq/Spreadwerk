from dataclasses import asdict
from datetime import UTC, datetime
from email.utils import formatdate
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

from model_features import SentimentCursor
from model_services import ModelServices
from news_feed import (ARCHIVE_RETENTION_SECONDS, MAX_FEED_BYTES, SCORE_FILE, Feed, Headline, NewsFeeds,
                       NewsScore, market_sentiment, parse_feed, read_news_scores, write_news_scores)


NOW = datetime(2026, 11, 19, 19, 30, tzinfo=UTC).timestamp()
COIN = Feed("Test", "https://example.org/crypto.xml")
MACRO = Feed("Fed Test", "https://example.org/fed.xml", macro=True)


def rss(*entries):
    items = "".join(f"<item><title>{title}</title><pubDate>{date}</pubDate></item>" for title, date in entries)
    return f"<rss><channel><language>en-US</language>{items}</channel></rss>".encode()


FRESH = "Thu, 19 Nov 2026 19:00:00 +0000"


class NewsFeedTest(TestCase):
    def test_feed_filters_non_english_unrelated_untimed_stale_and_future(self):
        data = rss(("&lt;b&gt;Bitcoin &amp; Ether rising&lt;/b&gt;", FRESH), ("Crypto markets fall", FRESH),
                   ("Interview about solar power", FRESH), ("ETH no zone", "2026-11-19T18:00:00"),
                   ("BTC stale", "2026-11-18T18:00:00+00:00"), ("BTC future", "2026-11-20T18:00:00Z"),
                   ("Bitcoin Cash gains on Ethereum Classic", FRESH))
        bitcoin, market, forks = parse_feed(data, COIN, now=NOW)
        self.assertEqual((bitcoin.text, bitcoin.symbols), ("Bitcoin & Ether rising", ("BTC", "ETH")))
        self.assertEqual(market.symbols, ())
        self.assertEqual(forks.symbols, ("BCH", "ETC"))
        self.assertEqual(parse_feed(data.replace(b"en-US", b"de-DE"), COIN, now=NOW), ())
        self.assertEqual(parse_feed(rss(("Federal Reserve issues statement", FRESH)), MACRO, now=NOW)[0].symbols, ())

    def test_rejects_dtd_non_feed_and_oversize_inputs(self):
        for data in (b'<!DOCTYPE rss [<!ENTITY x "ambiguous">]><rss/>', b'<html/>', b' ' * (MAX_FEED_BYTES + 1)):
            with self.subTest(n_bytes=len(data)), self.assertRaises(ValueError):
                parse_feed(data, COIN, now=NOW)

    def test_conditional_fetch_deduplication_and_cancellation(self):
        calls = []

        class Response(BytesIO):
            headers = {"ETag": '"probe"'}

        def fetch(request, *, timeout):
            self.assertEqual(timeout, 6)
            calls.append(request.full_url)
            if request.get_header("If-none-match"):
                raise HTTPError(request.full_url, 304, "Not modified", {}, None)
            return Response(rss(("Bitcoin live", FRESH)))

        feeds = NewsFeeds(feeds=(COIN, MACRO), open_request=fetch)
        result, states = feeds.collect(now=NOW)
        self.assertEqual(len(result), 1)
        self.assertEqual(states, {"Test": "ok", "Fed Test": "ok"})
        self.assertEqual(feeds.collect(now=NOW), ((), {"Test": "unchanged", "Fed Test": "unchanged"}))
        self.assertEqual(feeds.collect(now=NOW, cancelled=lambda: True), ((), {}))
        self.assertEqual(len(calls), 4)

    def test_retains_only_derived_scores_and_uses_observation_time(self):
        eth = NewsScore("a" * 64, "Coin", NOW - 300, NOW - 200, ("ETH",), -0.6, 0.8)
        macro = NewsScore("b" * 64, "Fed", NOW - 60, NOW - 30, (), 0.1, 0.2)
        stale = NewsScore("c" * 64, "Coin", NOW - ARCHIVE_RETENTION_SECONDS - 1, NOW - 2, ("BTC",), 0.1, 0.2)
        with TemporaryDirectory() as temp:
            path = Path(temp) / SCORE_FILE
            self.assertEqual(write_news_scores(path, (stale, eth, macro), now=NOW), (eth, macro))
            self.assertEqual([p.available_at for p in market_sentiment(read_news_scores(path, now=NOW), "Coinbase:ETH-EUR")],
                             [eth.available, macro.available])
            self.assertEqual([p.available_at for p in market_sentiment(read_news_scores(path, now=NOW), "BTCEUR")],
                             [macro.available])
            self.assertNotIn("text", path.read_text(encoding="utf-8"))
            self.assertFalse(path.with_suffix(".tmp").exists())
            self.assertTrue(SentimentCursor(market_sentiment((macro,), "BTC")).at(NOW - 45)[0] != macro.score)
            path.write_text(json.dumps([{**asdict(eth), "available": NOW + 1}]), encoding="utf-8")
            self.assertEqual(read_news_scores(path, now=NOW), ())

    def test_http_retry_after_pauses_one_origin_and_leaves_others_available(self):
        sibling = Feed("Other edition", "https://example.org/markets.xml")
        independent = Feed("Independent", "https://example.net/crypto.xml")
        calls = []

        class Response(BytesIO):
            headers = {}

        def fetch(request, *, timeout):
            calls.append(request.full_url)
            if len(calls) == 1:
                raise HTTPError(request.full_url, 429, "Too many requests",
                                {"Retry-After": formatdate(NOW + 90, usegmt=True)}, None)
            return Response(rss(("Bitcoin live", FRESH)))

        feeds = NewsFeeds(feeds=(COIN, sibling, independent), open_request=fetch)
        stories, statuses = feeds.collect(now=NOW)
        self.assertEqual(statuses, {"Test": "http_429", "Other edition": "backoff_http_429", "Independent": "ok"})
        self.assertEqual(len(stories), 1)
        feeds.collect(now=NOW + 60)
        self.assertEqual(calls.count(COIN.url), 1)
        feeds.collect(now=NOW + 90)
        self.assertEqual(calls.count(COIN.url), 2)

    def test_service_ingests_once_supplies_relevant_scores_and_can_pause(self):
        with TemporaryDirectory() as temp:
            service = ModelServices(Path(temp))
            service.set_news_paused(False)
            now = time.time()
            btc = Headline("a" * 64, "Test", "Bitcoin rises", now - 150, ("BTC",))
            eth = Headline("b" * 64, "Test", "Ethereum falls", now - 120, ("ETH",))
            feeds = SimpleNamespace(collect=lambda **kw: ((btc, eth), {"Test": "ok"}))
            pending = {}

            def score(stories):
                return "ready", tuple(NewsScore(story.digest, story.source, story.published, now - 10,
                                                story.symbols, -0.5, 0.7) for story in stories)

            with patch.object(service, "_score_news", side_effect=score) as call:
                service._poll_news(feeds, pending)
                service._poll_news(feeds, pending)
                call.assert_called_once()
            self.assertEqual(service.snapshot()["sentiment"]["news"]["scored"], 2)
            self.assertEqual(pending, {})
            service.live_proc = Event()
            service.offer((), now)
            self.assertEqual(service.live_queue.get_nowait()["sentiment"], ((now - 10, -0.5, 0.7),))
            self.assertEqual(service.set_news_paused(True)["active_scores"], 0)
            service.offer((), now + 1)
            self.assertEqual(service.live_queue.get_nowait()["sentiment"], ())
            self.assertEqual(service.snapshot()["sentiment"]["news"]["status"], "paused")
