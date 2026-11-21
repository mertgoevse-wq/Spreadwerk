"""Market-specific news gate from the local, timestamped GDELT archive.

The existing FinBERT path is trained on crypto headlines.  This module does not
pretend that a crypto model knows NVIDIA.  It matches archived headlines to a
market by name/symbol keywords, scores the headline with a small, explicit
finance lexicon, and blocks a primary entry only when negative coverage in the
previous three days crosses a threshold.

The archive is thin (a few months, not ten years).  A market with fewer than
``MIN_MATCHED`` matched articles is reported as ``insufficient_evidence`` and no
gate is claimed.  Headlines are matched with ``seen_utc`` strictly before the
decision bar, never by article publication date alone.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from model_features import BUY
from strategies import SIGNALS
from walk_forward import Costs, simulate

POSITIVE = {"beat", "beats", "record", "growth", "surge", "rally", "upgrade",
            "profit", "strong", "raise", "raises", "win", "wins", "approval",
            "expands", "demand", "higher", "gain", "gains", "outperform"}
NEGATIVE = {"miss", "misses", "cut", "cuts", "drop", "drops", "fall", "falls",
            "downgrade", "loss", "losses", "weak", "probe", "lawsuit", "fine",
            "layoff", "layoffs", "warning", "warns", "lower", "slump", "fraud",
            "bankruptcy", "recall", "strike", "delay", "delays"}
MIN_MATCHED = 30
MIN_NEWS_SIGNALS = 5
WINDOW_DAYS = 3
THRESHOLD = -0.5


def tone(title: str) -> float:
    """A bounded lexicon score in [-1, 1]; zero for a neutral headline."""
    words = {word.strip(".,:;!?()[]{}\"'").lower() for word in str(title).split()}
    positive = len(words & POSITIVE)
    negative = len(words & NEGATIVE)
    if positive + negative == 0:
        return 0.0
    return (positive - negative) / (positive + negative)


def market_keywords(symbol, name, category) -> set[str]:
    """Keywords long enough to avoid matching random three-letter noise."""
    keywords = set()
    stem = str(symbol).split(".")[0].split("=")[0].replace("^", "").upper()
    if len(stem) >= 3 and not stem.isdigit():
        keywords.add(stem.lower())
    for token in str(name).replace("/", " ").replace("-", " ").split():
        cleaned = token.strip(".,()").lower()
        if len(cleaned) >= 4 and cleaned not in {"index", "indexes"}:
            keywords.add(cleaned)
    special = {
        "Devisen": {"euro", "dollar", "yen", "franc", "yuan", "currency"},
        "Rohstoffe": {"gold", "silver", "platinum", "oil", "brent", "gas",
                      "copper", "corn", "wheat", "commodity"},
        "Indizes": {"stocks", "shares", "market", "index"},
        "Krypto": {"bitcoin", "ethereum", "crypto", "cryptocurrency", "solana", "xrp"},
    }
    keywords |= special.get(category, set())
    return keywords


def load_articles(db_path):
    path = Path(db_path)
    if not path.exists():
        return []
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as connection:
            rows = connection.execute(
                "SELECT title, seen_utc, domain FROM articles ORDER BY seen_utc").fetchall()
    except sqlite3.Error:
        return []
    out = []
    for title, seen, domain in rows:
        moment = None
        text = str(seen or "").strip().replace("Z", "+00:00")
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        out.append({"title": str(title or ""), "seen": moment, "domain": domain})
    return out


def matched(articles, keywords):
    return [article for article in articles
            if any(keyword in article["title"].lower() for keyword in keywords)]


def sentiment_before(articles, stamp, *, window_days=WINDOW_DAYS):
    """Sum of headline tones seen in ``[stamp - window, stamp)``."""
    end = datetime.fromtimestamp(int(stamp), UTC)
    start = end - timedelta(days=window_days)
    window = [article for article in articles if start <= article["seen"] < end]
    if not window:
        return 0.0, 0
    return round(sum(tone(article["title"]) for article in window), 4), len(window)


def gate_signals(bars, signals, articles, *, window_days=WINDOW_DAYS,
                 threshold=THRESHOLD, min_articles=1):
    out, blocked = {}, 0
    for index, action in signals.items():
        if action == BUY and 0 <= index < len(bars):
            score, count = sentiment_before(articles, bars[index].start,
                                            window_days=window_days)
            if count >= min_articles and score <= threshold:
                blocked += 1
                continue
        out[index] = action
    return out, blocked


def evaluate(symbol, name, category, bars, articles, *, family="momentum",
             costs=None, threshold=THRESHOLD, window_days=WINDOW_DAYS):
    keywords = market_keywords(symbol, name, category)
    matches = matched(articles, keywords)
    if len(matches) < MIN_MATCHED:
        return {"symbol": symbol, "status": "insufficient_evidence",
                "matched_articles": len(matches), "keywords": sorted(keywords),
                "reason": (f"Nur {len(matches)} passende Artikel; "
                           f"{MIN_MATCHED} nötig.")}
    signals = SIGNALS[family](bars)
    gated, blocked = gate_signals(bars, signals, matches, threshold=threshold,
                                  window_days=window_days)
    evaluated = sum(1 for index, action in signals.items()
                    if action == BUY and sentiment_before(matches, bars[index].start,
                                                          window_days=window_days)[1] > 0)
    if evaluated < MIN_NEWS_SIGNALS:
        return {"symbol": symbol, "status": "insufficient_evidence",
                "matched_articles": len(matches), "signals_with_news": evaluated,
                "reason": "Zu wenige Einstiege mit Nachrichtenfenster."}
    costs = costs or Costs(10, 5)
    first, last = 200, len(bars) - 1
    base = simulate(bars, signals, first, last, costs)
    gate = simulate(bars, gated, first, last, costs)
    return {"symbol": symbol, "status": "ok", "matched_articles": len(matches),
            "signals_with_news": evaluated, "blocked": blocked,
            "base": base, "gated": gate,
            "base_ending_eur": base["ending_eur"], "gated_ending_eur": gate["ending_eur"],
            "improved": gate["ending_eur"] > base["ending_eur"],
            "keywords": sorted(keywords),
            "note": "Lexikon-Stimmung, kein FinBERT-Urteil pro Markt."}


def review(data_dir, data, *, family="momentum", costs_by_symbol=None,
           threshold=THRESHOLD):
    from global_markets import BY_SYMBOL

    articles = load_articles(Path(data_dir) / "news-history.db")
    costs_by_symbol = costs_by_symbol or {}
    rows, insufficient = [], 0
    for symbol, (bars, _rules) in sorted(data.items()):
        info = BY_SYMBOL.get(symbol)
        if info is None or len(bars) < 300:
            continue
        result = evaluate(symbol, info.name, info.category, bars, articles,
                          family=family, costs=costs_by_symbol.get(symbol),
                          threshold=threshold)
        result["name"] = info.name
        result["category"] = info.category
        if result["status"] == "ok":
            rows.append(result)
        else:
            insufficient += 1
    improved = [row["symbol"] for row in rows if row["improved"]]
    return {"mode": "PAPER_ONLY", "source": "data/news-history.db (GDELT DOC 2.0)",
            "articles": len(articles), "evaluated": len(rows),
            "insufficient": insufficient, "improved": improved,
            "threshold": threshold, "window_days": WINDOW_DAYS,
            "rows": rows,
            "note": ("Nur Titel mit genug passenden Artikeln werden bewertet. "
                     "Das Lexikon ist absichtlich klein und kein Ersatz für ein "
                     "marktspezifisch trainiertes Modell.")}
