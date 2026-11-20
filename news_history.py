"""Resumable, provenance-first news history for causal research.

The importer stores only what a free source can prove: the article URL, its
headline, the source and the time the aggregator first published it. Every
window is recorded with its status, so an interrupted backfill resumes where it
stopped instead of re-downloading or silently skipping years.

Source: the GDELT 2.0 DOC API (https://api.gdeltproject.org/api/v2/doc/doc),
free, no key, documented rate limit of one request every five seconds. GDELT
returns at most 250 articles per window; a window that hits the cap is marked
``truncated`` so the report never pretends to be complete.

Raw data stays in ``<data-dir>/news-history.db`` (git-ignored). Nothing in this
module can place an order or change a model.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
import time
from contextlib import closing
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen

SOURCE = "gdelt-doc-2.0"
DEFAULT_QUERY = "(bitcoin OR ethereum OR cryptocurrency OR stablecoin OR solana OR ripple)"
MAX_RECORDS = 250
MIN_INTERVAL_S = 10.0
DEFAULT_RETRIES = 2
DEFAULT_BACKOFF_S = 25.0
API = "https://api.gdeltproject.org/api/v2/doc/doc"

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS articles ("
    "id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE, domain TEXT, title TEXT, "
    "seen_utc TEXT NOT NULL, fetched_at TEXT NOT NULL, source TEXT NOT NULL, query TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS imports ("
    "window_start TEXT NOT NULL, window_end TEXT NOT NULL, query TEXT NOT NULL, "
    "status TEXT NOT NULL, fetched INTEGER NOT NULL, inserted INTEGER NOT NULL, "
    "duplicates INTEGER NOT NULL, truncated INTEGER NOT NULL, error TEXT, updated_at TEXT NOT NULL, "
    "PRIMARY KEY (window_start, window_end, query))",
    "CREATE INDEX IF NOT EXISTS articles_seen ON articles(seen_utc)",
)


def _parse_seen(value) -> datetime | None:
    """GDELT ``seendate`` is ``YYYYMMDDTHHMMSSZ``; anything else is unknown."""
    if not isinstance(value, str) or len(value) != 16 or value[8] != "T" or not value.endswith("Z"):
        return None
    try:
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def _canonical(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.rstrip("/")
    return f"{host}{path}"


def _domain(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


class NewsHistory:
    def __init__(self, path, *, query: str = DEFAULT_QUERY, fetch=None, sleep=None,
                 interval_s: float = MIN_INTERVAL_S, retries: int = DEFAULT_RETRIES,
                 backoff_s: float = DEFAULT_BACKOFF_S):
        self.path = Path(path)
        self.query = query
        self.fetch = fetch or self._http_fetch
        self.sleep = sleep or time.sleep
        self.interval = max(0.0, float(interval_s))
        self.retries = max(0, int(retries))
        self.backoff = max(0.0, float(backoff_s))
        self._last_call = 0.0
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            for statement in SCHEMA:
                db.execute(statement)

    # -- transport -------------------------------------------------------
    def _http_fetch(self, start: datetime, end: datetime) -> dict:
        params = (
            f"query={quote_plus(self.query)}&mode=artlist&format=json"
            f"&startdatetime={start.strftime('%Y%m%d%H%M%S')}"
            f"&enddatetime={end.strftime('%Y%m%d%H%M%S')}"
            f"&maxrecords={MAX_RECORDS}&sort=datedesc"
        )
        request = Request(f"{API}?{params}", headers={"User-Agent": "Spreadwerk-Research/1.0"})
        with urlopen(request, timeout=30) as response:
            payload = response.read().decode("utf-8", "replace")
        if not payload.strip():
            return {"articles": []}
        return json.loads(payload)

    # -- write path ------------------------------------------------------
    def imported(self, start: datetime, end: datetime) -> str | None:
        with closing(sqlite3.connect(self.path)) as db, db:
            row = db.execute(
                "SELECT status FROM imports WHERE window_start=? AND window_end=? AND query=?",
                (start.isoformat(), end.isoformat(), self.query),
            ).fetchone()
        return row[0] if row else None

    def import_window(self, start: datetime, end: datetime) -> dict:
        """Fetch one bounded window and store its articles exactly once."""
        if start.tzinfo is None or end.tzinfo is None or end <= start:
            raise ValueError("Fenster braucht zeitzonenbewusste, aufsteigende Grenzen.")
        previous = self.imported(start, end)
        if previous == "ok":
            return {"status": "reused", "window_start": start.isoformat(), "window_end": end.isoformat()}

        now = datetime.now(UTC).isoformat()
        error = None
        articles: list[dict] = []
        for attempt in range(self.retries + 1):
            wait = self.interval - (time.monotonic() - self._last_call)
            if wait > 0:
                self.sleep(wait)
            self._last_call = time.monotonic()
            try:
                payload = self.fetch(start, end)
                rows = payload.get("articles") if isinstance(payload, dict) else None
                articles = [row for row in (rows or ()) if isinstance(row, dict)]
                error = None
                break
            except HTTPError as exc:
                error = f"HTTP {exc.code}"
                if exc.code in (429, 503) and attempt < self.retries:
                    self.sleep(self.backoff * (attempt + 1))
                    continue
                break
            except (URLError, TimeoutError, ValueError, OSError) as exc:
                error = f"{type(exc).__name__}: {exc}"[:200]
                if attempt < self.retries:
                    self.sleep(self.backoff * (attempt + 1))
                    continue
                break

        inserted = duplicates = unknown = 0
        if error is None:
            with closing(sqlite3.connect(self.path)) as db, db:
                for row in articles:
                    url = row.get("url")
                    seen = _parse_seen(row.get("seendate"))
                    if not isinstance(url, str) or seen is None:
                        unknown += 1
                        continue
                    key = _canonical(url)
                    if not key:
                        unknown += 1
                        continue
                    cursor = db.execute(
                        "INSERT OR IGNORE INTO articles(url, domain, title, seen_utc, fetched_at, "
                        "source, query) VALUES (?,?,?,?,?,?,?)",
                        (key, _domain(url), str(row.get("title") or "")[:400], seen.isoformat(),
                         now, SOURCE, self.query),
                    )
                    inserted += cursor.rowcount
                    duplicates += 0 if cursor.rowcount else 1
            if unknown:
                error = f"unknown_timestamp_or_url:{unknown}"

        status = "ok" if error is None else "error"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO imports(window_start, window_end, query, status, fetched, inserted, "
                "duplicates, truncated, error, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(window_start, window_end, query) DO UPDATE SET status=excluded.status, "
                "fetched=excluded.fetched, inserted=excluded.inserted, "
                "duplicates=excluded.duplicates, truncated=excluded.truncated, "
                "error=excluded.error, updated_at=excluded.updated_at",
                (start.isoformat(), end.isoformat(), self.query, status, len(articles), inserted,
                 duplicates, int(len(articles) >= MAX_RECORDS), error, now),
            )
        return {
            "status": status, "window_start": start.isoformat(), "window_end": end.isoformat(),
            "fetched": len(articles), "inserted": inserted, "duplicates": duplicates,
            "truncated": len(articles) >= MAX_RECORDS, "error": error,
        }

    def backfill(self, start: date, end: date, *, step_days: int = 1, max_windows: int | None = None,
                 should_stop=None) -> dict:
        """Resume a bounded backfill; complete windows are reused, not refetched."""
        step = timedelta(days=max(1, int(step_days)))
        cursor = datetime.combine(start, datetime.min.time(), tzinfo=UTC)
        limit = datetime.combine(end, datetime.min.time(), tzinfo=UTC)
        done = reused = failed = 0
        while cursor < limit:
            if max_windows is not None and done + reused + failed >= max_windows:
                break
            if should_stop is not None and should_stop():
                break
            window_end = min(cursor + step, limit)
            result = self.import_window(cursor, window_end)
            if result["status"] == "ok":
                done += 1
            elif result["status"] == "reused":
                reused += 1
            else:
                # A throttled window stays recorded as failed so a later pass
                # retries it; it must not stop the whole backfill silently.
                failed += 1
            cursor = window_end
        return {"imported": done, "reused": reused, "failed": failed,
                "next_window": cursor.isoformat()}

    # -- read path -------------------------------------------------------
    def articles_known_at(self, moment: datetime, *, lookback_hours: float = 24.0) -> list[dict]:
        """Only headlines already published at the decision time."""
        if moment.tzinfo is None:
            raise ValueError("Entscheidungszeit braucht eine Zeitzone.")
        lower = (moment - timedelta(hours=max(0.0, lookback_hours))).isoformat()
        with closing(sqlite3.connect(self.path)) as db, db:
            rows = db.execute(
                "SELECT url, domain, title, seen_utc FROM articles WHERE seen_utc <= ? AND seen_utc >= ? "
                "ORDER BY seen_utc DESC", (moment.isoformat(), lower),
            ).fetchall()
        return [dict(url=url, domain=domain, title=title, seen_utc=seen) for url, domain, title, seen in rows]

    def coverage(self, start: date, end: date) -> dict:
        with closing(sqlite3.connect(self.path)) as db, db:
            rows = db.execute(
                "SELECT window_start, status, fetched, inserted, truncated, error FROM imports "
                "WHERE query=? ORDER BY window_start", (self.query,),
            ).fetchall()
            total = db.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        months: dict[str, dict] = defaultdict(
            lambda: {"windows": 0, "ok": 0, "failed": 0, "fetched": 0, "inserted": 0, "truncated": 0})
        for window_start, status, fetched, inserted, truncated, _error in rows:
            month = str(window_start)[:7]
            bucket = months[month]
            bucket["windows"] += 1
            bucket["ok" if status == "ok" else "failed"] += 1
            bucket["fetched"] += int(fetched or 0)
            bucket["inserted"] += int(inserted or 0)
            bucket["truncated"] += int(truncated or 0)

        expected = []
        cursor = date(start.year, start.month, 1)
        while cursor <= end:
            expected.append(f"{cursor.year:04d}-{cursor.month:02d}")
            cursor = date(cursor.year + (cursor.month == 12), (cursor.month % 12) + 1, 1)
        missing = [month for month in expected if month not in months]
        incomplete = [month for month in expected
                      if month in months and (months[month]["failed"] or months[month]["truncated"])]
        return {
            "source": SOURCE,
            "query": self.query,
            "articles": total,
            "months_expected": len(expected),
            "months_with_data": len([m for m in expected if m in months]),
            "missing_months": missing,
            "incomplete_months": incomplete,
            "months": {month: dict(months[month]) for month in sorted(months)},
        }

    def report(self, start: date, end: date, path: Path | None = None) -> dict:
        payload = self.coverage(start, end)
        payload["generated_at"] = datetime.now(UTC).isoformat()
        payload["decision_gate"] = "articles_known_at() uses seen_utc <= decision time only"
        payload["limitations"] = [
            "GDELT returns at most 250 articles per window; truncated windows are flagged.",
            "Seen time is the aggregator's publication time, not a guarantee of the exchange decision time.",
            "No full text is stored, only URL and headline.",
        ]
        if path is not None:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resumierbarer Nachrichten-Import (GDELT, frei).")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--start", default="2021-01-01")
    parser.add_argument("--end", default="2026-11-19")
    parser.add_argument("--step-days", type=int, default=1)
    parser.add_argument("--max-windows", type=int, default=30)
    parser.add_argument("--query", default=DEFAULT_QUERY)
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir)
    history = NewsHistory(data_dir / "news-history.db", query=args.query)
    start = date.fromisoformat(args.start)
    end = date.fromisoformat(args.end)
    if not args.report_only:
        result = history.backfill(start, end, step_days=args.step_days,
                                  max_windows=max(args.max_windows, 0) or None)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    report = history.report(start, end, data_dir / "models" / "news-history-coverage.json")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
