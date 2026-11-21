"""Bounded, public headline intake and a local archive of derived FinBERT scores."""

from dataclasses import asdict, dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html.parser import HTMLParser
from http.client import HTTPException
import json
from math import isfinite
import re
import time
import unicodedata
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

from http_retry import retry_after_seconds
from model_features import Sentiment


MAX_FEED_BYTES = 256 * 1024
MAX_FEED_ITEMS = 30
MAX_HEADLINE = 512
MAX_NEWS_AGE = 3 * 3600
MAX_PENDING = 96
MAX_BATCH = 12
NEWS_POLL_SECONDS = 30
ARCHIVE_RETENTION_SECONDS = 30 * 86_400
MAX_SCORE_ROWS = 1_024
MAX_ARCHIVE_BYTES = 512 * 1024
SCORE_FILE = "finbert-news-scores.json"


@dataclass(frozen=True)
class Feed:
    name: str
    url: str
    macro: bool = False


# https://www.coindesk.com/coindesk-news/2021/09/17/coindesk-rss
# https://cointelegraph.com/rss
# https://www.federalreserve.gov/feeds/feeds.htm
FEEDS = (
    Feed("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss"),
    Feed("Cointelegraph", "https://cointelegraph.com/rss"),
    Feed("Reuters Crypto", "https://news.google.com/rss/search?q=when:1h+site:reuters.com+(crypto+OR+bitcoin+OR+ethereum+OR+stablecoin)&hl=en-US&gl=US&ceid=US:en"),
    Feed("Reuters Markets", "https://news.google.com/rss/search?q=when:1h+site:reuters.com+(markets+OR+stocks+OR+fed+OR+inflation)&hl=en-US&gl=US&ceid=US:en", macro=True),
    Feed("AP Business", "https://news.google.com/rss/search?q=when:1h+site:apnews.com+(markets+OR+stocks+OR+crypto+OR+fed)&hl=en-US&gl=US&ceid=US:en", macro=True),
    Feed("CNBC Markets", "https://news.google.com/rss/search?q=when:1h+site:cnbc.com+(markets+OR+stocks+OR+crypto+OR+fed)&hl=en-US&gl=US&ceid=US:en"),
    Feed("MarketWatch", "https://news.google.com/rss/search?q=when:1h+site:marketwatch.com+(markets+OR+stocks+OR+fed)&hl=en-US&gl=US&ceid=US:en", macro=True),
    Feed("Bloomberg Markets", "https://news.google.com/rss/search?q=when:1h+site:bloomberg.com+(crypto+OR+markets+OR+fed)&hl=en-US&gl=US&ceid=US:en", macro=True),
    Feed("Binance News", "https://news.google.com/rss/search?q=when:2h+site:binance.com+(listing+OR+delisting+OR+announcement)&hl=en-US&gl=US&ceid=US:en"),
    Feed("Rohstoffe", "https://news.google.com/rss/search?q=when:2h+(gold+OR+oil+OR+copper)+price&hl=en-US&gl=US&ceid=US:en", macro=True),
    Feed("NVIDIA & Chips", "https://news.google.com/rss/search?q=when:1h+(NVIDIA+OR+semiconductor+OR+AI+chips)&hl=en-US&gl=US&ceid=US:en", macro=True),
    Feed("DAX & Europa", "https://news.google.com/rss/search?q=when:1h+(DAX+OR+European+stocks+OR+ECB)&hl=en-US&gl=US&ceid=US:en", macro=True),
    Feed("Federal Reserve", "https://www.federalreserve.gov/feeds/press_monetary.xml", macro=True),
    Feed("EZB", "https://www.ecb.europa.eu/rss/press.html", macro=True),
)

_NAMES = {
    "BTC": ("bitcoin",), "ETH": ("ethereum", "ether"), "SOL": ("solana",),
    "XRP": (), "LINK": ("chainlink",), "DOGE": ("dogecoin",), "ADA": ("cardano",),
    "AVAX": ("avalanche",), "DOT": ("polkadot",), "LTC": ("litecoin",),
    "BNB": ("bnb chain", "binance coin"), "TRX": ("tron",), "SUI": (),
    "XLM": ("stellar lumens",), "BCH": ("bitcoin cash",),
    "ETC": ("ethereum classic",), "ZEC": ("zcash",), "XMR": ("monero",),
    "USDC": (), "USDT": ("tether",),
    # World-market coverage: equities, indices and commodities.
    "NVDA": ("nvidia",), "AAPL": ("apple",), "MSFT": ("microsoft",),
    "GOOGL": ("alphabet", "google"), "AMZN": ("amazon",), "META": ("meta platforms",),
    "TSLA": ("tesla",), "AMD": ("amd",), "AVGO": ("broadcom",), "TSM": ("tsmc", "taiwan semiconductor"),
    "JPM": ("jpmorgan",), "XOM": ("exxon",), "LLY": ("eli lilly",), "NFLX": ("netflix",),
    "SAP": ("sap se",), "SIE": ("siemens",), "ALV": ("allianz",), "ASML": ("asml",),
    "GOLD": ("gold", "bullion"), "SILVER": ("silver",), "OIL": ("crude oil", "wti", "brent"),
    "COPPER": ("copper",), "SPX": ("s&p 500", "s&p500"), "NDX": ("nasdaq",),
    "DAX": ("dax",), "FTSE": ("ftse",), "NIKKEI": ("nikkei",), "EURO": ("euro zone", "ecb"),
}
_SYMBOL = re.compile(r"[A-Z0-9]{1,30}")
_GLOBAL_CRYPTO = re.compile(r"\b(?:crypto(?:currency)?|digital[- ]asset) markets?\b", re.I)
_DTD = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.I)


@dataclass(frozen=True)
class Headline:
    digest: str
    source: str
    text: str
    published: float
    symbols: tuple[str, ...]


@dataclass(frozen=True)
class NewsScore:
    digest: str
    source: str
    published: float
    available: float
    symbols: tuple[str, ...]
    score: float
    confidence: float


class _PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def _plain_text(value):
    parser = _PlainText()
    parser.feed(value)
    parser.close()
    return " ".join(unicodedata.normalize("NFKC", " ".join(parser.parts)).split())[:MAX_HEADLINE]


def _published(value):
    try:
        instant = datetime.fromisoformat(value.strip())
    except ValueError:
        instant = parsedate_to_datetime(value)
    if instant.tzinfo is None:
        raise ValueError("News publishes no time zone.")
    return instant.timestamp()


def _relevant_symbols(title):
    words = re.findall(r"\b[A-Z0-9]+\b", title)
    plain = re.sub(r"\bbitcoin\s+cash\b", "BCH", title, flags=re.I)
    plain = re.sub(r"\bethereum\s+classic\b", "ETC", plain, flags=re.I)
    return tuple(symbol for symbol, names in _NAMES.items() if (
        symbol in words or any(re.search(rf"\b{re.escape(name)}\b", plain, re.I) for name in names)
        or symbol in {"BCH", "ETC"} and re.search(rf"\b{symbol}\b", plain)
    ))


def parse_feed(raw, feed, *, now):
    """Read English RSS/Atom headlines with explicit time zones and market relevance."""
    if len(raw) > MAX_FEED_BYTES:
        raise ValueError("RSS response is too large.")
    content = raw.decode("utf-8-sig")
    if _DTD.search(content) or "\x00" in content:
        raise ValueError("Unsupported XML declaration.")
    root = ElementTree.fromstring(content)
    if root.tag.rsplit("}", 1)[-1] not in {"rss", "RDF", "feed"}:
        raise ValueError("Unsupported feed document.")
    ns = {"ns": "*"}
    language = root.get("{http://www.w3.org/XML/1998/namespace}lang") or root.findtext("ns:channel/ns:language", namespaces=ns)
    if language and language.lower().split("-")[0] != "en":
        return ()
    entries = (entry for entry in root.iter() if entry.tag.rsplit("}", 1)[-1] in {"item", "entry"})
    results = {}
    for index, item in enumerate(entries):
        if index >= MAX_FEED_ITEMS:
            break
        item_language = item.get("{http://www.w3.org/XML/1998/namespace}lang")
        if item_language and item_language.lower().split("-")[0] != "en":
            continue
        title_node = item.find("{*}title")
        title = _plain_text(" ".join(title_node.itertext())) if title_node is not None else ""
        date = next((value for field in ("pubDate", "published", "date", "updated")
                     if (value := item.findtext(f"{{*}}{field}"))), "")
        try:
            published = _published(date)
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        if len(title) < 5 or not 0 <= now - published <= MAX_NEWS_AGE:
            continue
        symbols = _relevant_symbols(title)
        if not symbols and not (feed.macro or _GLOBAL_CRYPTO.search(title)):
            continue
        normalized = " ".join(re.findall(r"\w+", title.casefold()))
        digest = sha256(normalized.encode("utf-8")).hexdigest()
        results.setdefault(digest, Headline(digest, feed.name, title, published, symbols))
    return tuple(results.values())


class _FeedRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        before, after = urlsplit(request.full_url), urlsplit(newurl)
        if after.scheme != "https" or after.netloc != before.netloc:
            raise HTTPError(request.full_url, code, "RSS redirect outside publisher rejected.", headers, fp)
        return super().redirect_request(request, fp, code, msg, headers, newurl)


class NewsFeeds:
    def __init__(self, *, feeds=FEEDS, open_request=None):
        self.feeds = feeds
        self.open_request = open_request or build_opener(_FeedRedirect()).open
        self.validators = {}
        self.backoff = {}
        self.failures = {}

    def _defer(self, key, reason, now, delay):
        deadline, _ = self.backoff.get(key, (0, ""))
        self.backoff[key] = max(now + delay, deadline), reason

    def _retry_later(self, feed, now):
        failures = min(5, self.failures.get(feed, 0) + 1)
        self.failures[feed] = failures
        self._defer(feed, "unavailable", now, min(900, NEWS_POLL_SECONDS * 2 ** (failures - 1)))

    def collect(self, *, now, cancelled=lambda: False):
        stories, statuses = {}, {}
        for feed in self.feeds:
            if cancelled():
                break
            origin = urlsplit(feed.url).netloc
            deadline, reason = max(self.backoff.get(feed.name, (0, "")),
                                   self.backoff.get(origin, (0, "")))
            if now < deadline:
                statuses[feed.name] = "backoff_" + reason
                continue
            headers = {
                "User-Agent": "Spreadwerk/3 (public RSS; local paper research)",
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
                **self.validators.get(feed.name, {}),
            }
            try:
                request = Request(feed.url, headers=headers)
                with self.open_request(request, timeout=6) as response:
                    parsed = parse_feed(response.read(MAX_FEED_BYTES + 1), feed, now=now)
                    self.validators[feed.name] = {
                        conditional: response.headers[key] for key, conditional in
                        (("ETag", "If-None-Match"), ("Last-Modified", "If-Modified-Since"))
                        if response.headers.get(key)
                    }
                statuses[feed.name] = "ok"
                self.failures.pop(feed.name, None)
                for story in parsed:
                    stories.setdefault(story.digest, story)
            except HTTPError as exc:
                statuses[feed.name] = "unchanged" if exc.code == 304 else f"http_{exc.code}"
                delay = retry_after_seconds(exc.headers.get("Retry-After") if exc.headers else None, now=now)
                if exc.code in (429, 503):
                    self._defer(origin, statuses[feed.name], now, max(delay or 0, NEWS_POLL_SECONDS))
                elif exc.code in (401, 403, 404, 410):
                    self._defer(feed.name, statuses[feed.name], now, max(delay or 0, 3600))
                elif exc.code >= 500:
                    self._retry_later(feed.name, now)
                elif exc.code == 304:
                    self.failures.pop(feed.name, None)
                exc.close()
            except (OSError, ValueError, HTTPException, ElementTree.ParseError):
                statuses[feed.name] = "unavailable"
                self._retry_later(feed.name, now)
        return tuple(stories.values()), statuses


def _checked_scores(records, now):
    kept = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        try:
            entry = NewsScore(**record)
            values = (entry.published, entry.available, entry.score, entry.confidence)
            if (not isinstance(entry.digest, str) or not re.fullmatch(r"[a-f0-9]{64}", entry.digest)
                    or not isinstance(entry.source, str) or len(entry.source) > 80
                    or not all(type(value) in (int, float) and isfinite(value) for value in values)
                    or not now - ARCHIVE_RETENTION_SECONDS <= entry.published <= entry.available <= now
                    or not -1 <= entry.score <= 1 or not 0 <= entry.confidence <= 1
                    or not isinstance(entry.symbols, (tuple, list)) or len(entry.symbols) > len(_NAMES)
                    or not all(isinstance(symbol, str) and _SYMBOL.fullmatch(symbol) for symbol in entry.symbols)):
                continue
            kept[entry.digest] = NewsScore(entry.digest, entry.source, entry.published, entry.available,
                                           tuple(entry.symbols), entry.score, entry.confidence)
        except (OverflowError, TypeError, ValueError):
            continue
    return tuple(sorted(kept.values(), key=lambda item: item.available)[-MAX_SCORE_ROWS:])


def read_news_scores(path, *, now=None):
    """Load derived scores without allowing a corrupt or unbounded file into training."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_ARCHIVE_BYTES + 1)
        payload = json.loads(raw) if len(raw) <= MAX_ARCHIVE_BYTES else None
        if isinstance(payload, list):
            return _checked_scores(payload, time.time() if now is None else now)
    except (OSError, ValueError, RecursionError):
        pass
    return ()


def write_news_scores(path, rows, *, now):
    retained = _checked_scores((asdict(row) for row in rows), now)
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    try:
        pending.write_text(json.dumps([asdict(row) for row in retained], separators=(",", ":"), allow_nan=False),
                           encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
    return retained


def market_sentiment(rows, market, *, now=None):
    """Adapt per-coin and global scores to the model's causal timestamp cursor."""
    native = market.rsplit(":", 1)[-1].upper().replace("/", "").replace("-", "")
    symbol = native[:-3] if native.endswith("EUR") else native
    return tuple(Sentiment(row.available, row.score, row.confidence) for row in rows
                 if (not row.symbols or symbol in row.symbols)
                 and (now is None or now - MAX_NEWS_AGE <= row.available <= now))
