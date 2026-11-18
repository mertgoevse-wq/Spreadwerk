"""Chronological historical quote calibration. It has no execution side effects."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import csv
from datetime import date, datetime, timedelta, timezone
import gzip
from http.client import HTTPException
import json
import math
from pathlib import Path
import tempfile
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from research_catalog import (
    BROAD_MONTHS, BROAD_SYMBOL_LIMIT, METADATA, Job, discover, public_id,
    requested_venues, selected_symbols,
)
from research_staging import ArchiveStaging, ResearchCancelled, check_cancel


SYMBOLS = ("BTC", "ETH", "SOL", "XRP", "LINK")
TAKER_FEE = {"kraken": 0.008, "coinbase": 0.006, "bitstamp": 0.005, "bitvavo": 0.0025, "binance": 0.001}
TRADE_EUR = 12.50
SLIPPAGE = 0.0005
SECOND = 1_000_000
DELAY = 250_000
MAX_AGE = 500_000
MINIMUM_BUFFER_BPS = 2.0
LOSS_BINS_PER_BPS = 10
OVERFLOW_LOSS_BIN = 10_001
WORKERS = 2
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
TARDIS_DOCS = "https://docs.tardis.dev/downloadable-csv-files/overview"
QUOTE_DOCS = "https://docs.tardis.dev/downloadable-csv-files/data-types#quotes"
FEE_DOCS = {
    "kraken": "https://www.kraken.com/pro/fees",
    "coinbase": "https://help.coinbase.com/en/exchange/trading-and-funding/exchange-fees",
    "bitstamp": "https://www.bitstamp.net/fee-schedule",
    "bitvavo": "https://bitvavo.com/en/fees",
    "binance": "https://www.binance.com/en/fee/trading",
}
BOOK_FIELDS = ("ask_price", "bid_price", "ask_amount", "bid_amount")


def _sample_days(now: datetime, months: int) -> tuple[date, ...]:
    # Allow the provider a day to publish the archive after the UTC session ends.
    latest_complete = now.date() - timedelta(days=2)
    day = latest_complete.replace(day=1)
    days = []
    for _ in range(months):
        days.append(day)
        day = (day - timedelta(days=1)).replace(day=1)
    return tuple(reversed(days))


def _local_days(directory: Path, today: date) -> set[date]:
    days = set()
    for folder in directory.glob("????-??-??"):
        try:
            day = date.fromisoformat(folder.name)
        except ValueError:
            continue
        if day < today and folder.is_dir() and any(folder.glob("*.csv.gz")):
            days.add(day)
    return days


def _fallback_id(day, symbol, venue):
    # Kraken's archive changed from XBT/EUR to BTC/EUR in July 2026.
    if venue == "kraken" and symbol == "BTC" and day < date(2026, 7, 10):
        symbol = "XBT"
    separator = "" if venue in ("bitstamp", "binance") else "-"
    return f"{symbol}{separator}EUR"


def _archive_url(day, archive_id, venue):
    return f"https://datasets.tardis.dev/v1/{venue}/quotes/{day:%Y/%m/%d}/{archive_id}.csv.gz"


@contextmanager
def _archive(source: Path | str, staging, cancel):
    if isinstance(source, Path):
        with gzip.open(source, "rt", encoding="utf-8", newline="") as stream:
            yield stream
        return
    request = Request(source, headers={"User-Agent": "Tradingbot historical quote research/2.0"})
    with urlopen(request, timeout=20) as raw, staging.archive() as path:
        size = 0
        deadline = monotonic() + 180
        with path.open("wb") as output:
            while chunk := raw.read(256 * 1024):
                check_cancel(cancel)
                size += len(chunk)
                if size > MAX_ARCHIVE_BYTES:
                    raise ValueError("Tagesarchiv überschreitet 128 MiB")
                if monotonic() > deadline:
                    raise TimeoutError("Zeitlimit für Tagesarchiv überschritten")
                output.write(chunk)
        with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
            yield stream


def _quote_events(stream, venue, symbol, start, end, counts, cancel):
    reader = csv.reader(stream)
    header = next(reader, ())
    exchange, market, received, ask_px, bid_px, ask_qty, bid_qty = [
        header.index(field) for field in ("exchange", "symbol", "local_timestamp", *BOOK_FIELDS)
    ]
    previous = start
    permitted = {symbol + "-EUR", symbol + "/EUR", symbol + "EUR"}
    if venue == "kraken" and symbol == "BTC":
        permitted.update(("XBT-EUR", "XBT/EUR"))
    for index, row in enumerate(reader):
        if index % 4096 == 0:
            check_cancel(cancel)
        timestamp = int(row[received])
        if not start <= timestamp < end:
            continue
        if row[exchange] != venue or row[market] not in permitted:
            raise ValueError("Markt oder Börse stimmt im Archiv nicht überein")
        if timestamp < previous:
            raise ValueError("Empfangszeit im Archiv ist nicht chronologisch")
        previous = timestamp
        counts["updates"] += 1
        # Missing sizes or either side of the book must invalidate the previous quote.
        ask = float(row[ask_px] or "nan")
        bid = float(row[bid_px] or "nan")
        ask_amount = float(row[ask_qty] or "nan")
        bid_amount = float(row[bid_qty] or "nan")
        if 0 < bid <= ask < math.inf and 0 < ask_amount < math.inf and 0 < bid_amount < math.inf:
            yield timestamp, (ask, bid, ask_amount, bid_amount)
        else:
            counts["invalid_books"] += 1
            yield timestamp, None


def _grid(events, start, end, cancel):
    current = None
    received = start
    event = next(events, None)
    for instant in range(start, end, SECOND):
        if (instant - start) % (SECOND * 4096) == 0:
            check_cancel(cancel)
        for checkpoint in (instant, instant + DELAY):
            while event is not None and event[0] <= checkpoint:
                received, current = event
                event = next(events, None)
            yield current if checkpoint - received <= MAX_AGE else None
    # Consume to EOF so late updates are counted and gzip integrity is checked.
    for _ in events:
        pass


def _quote_margin(buy_book, sell_book, buy_fee, sell_fee, quantity=None):
    if buy_book is None or sell_book is None:
        return None
    ask, _, ask_amount, _ = buy_book
    _, bid, _, bid_amount = sell_book
    cost = ask * (1 + SLIPPAGE) * (1 + buy_fee)
    proceeds = bid * (1 - SLIPPAGE) * (1 - sell_fee)
    if not 0 < cost < math.inf:
        return None
    if quantity is None:
        quantity = TRADE_EUR / cost
    margin = (proceeds / cost - 1) * 10_000
    if min(ask_amount, bid_amount) < quantity or not math.isfinite(margin):
        return None
    return quantity, margin


def _route_name(route):
    return "_to_".join(route)


def _route_stats():
    return {
        "sized_decision_rows": 0,
        "paired_delay_rows": 0,
        "max_at_decision_bps": None,
        "positive_at_decision": 0,
        "signals": 0,
        "unavailable_after_delay": 0,
        "positive_after_delay": 0,
        "max_signal_after_delay_bps": None,
    }


def _score_instant(books, delayed, route, stats, losses, buffer, fees):
    buy, sell = route
    initial = _quote_margin(books[buy], books[sell], fees[buy], fees[sell])
    if initial is None:
        return
    quantity, decision_bps = initial
    stats["sized_decision_rows"] += 1
    stats["positive_at_decision"] += int(decision_bps > 0)
    best_decision = stats["max_at_decision_bps"]
    stats["max_at_decision_bps"] = decision_bps if best_decision is None else max(best_decision, decision_bps)
    observed = _quote_margin(delayed[buy], delayed[sell], fees[buy], fees[sell], quantity)
    if observed is not None:
        stats["paired_delay_rows"] += 1
        if losses is not None:
            loss = max(0, decision_bps - observed[1]) * LOSS_BINS_PER_BPS
            bucket = OVERFLOW_LOSS_BIN if loss >= OVERFLOW_LOSS_BIN else math.ceil(loss)
            losses[bucket] += 1
    if buffer is None or decision_bps <= buffer:
        return
    stats["signals"] += 1
    if observed is None:
        stats["unavailable_after_delay"] += 1
    else:
        delay_bps = observed[1]
        stats["positive_after_delay"] += int(delay_bps > 0)
        best_delay = stats["max_signal_after_delay_bps"]
        stats["max_signal_after_delay_bps"] = delay_bps if best_delay is None else max(best_delay, delay_bps)


def _load_grid(job, venue, staging, cancel):
    day, symbol, source = job.day, job.symbol, job.sources[venue]
    coverage = {"source": str(source), "updates": 0, "invalid_books": 0}
    start = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()) * SECOND
    end = start + 86_400 * SECOND
    try:
        check_cancel(cancel)
        with _archive(source, staging, cancel) as stream:
            events = _quote_events(stream, venue, symbol, start, end, coverage, cancel)
            samples = list(_grid(events, start, end, cancel))
        if not coverage["updates"]:
            raise ValueError("Archiv enthält keine Kurse für diesen UTC-Tag")
    except HTTPError as exc:
        coverage["error"] = f"HTTP {exc.code}"
        exc.close()
    except (OSError, HTTPException, EOFError, ValueError, IndexError, csv.Error) as exc:
        coverage["error"] = "Abruf fehlgeschlagen oder Zeitlimit überschritten" if isinstance(
            exc, (URLError, TimeoutError)
        ) else str(exc)
    if "error" in coverage:
        return [], coverage
    return samples, coverage


def _replay_day(job, buffers, staging, cancel, fees):
    coverage = {}
    stats = {route: _route_stats() for route in job.routes}
    losses = {route: Counter() for route in stats} if buffers is None else {}
    counts = {"date": job.day.isoformat(), "market": job.symbol + "-EUR", "valid_seconds": 0, "venues": coverage}
    books = {}
    for venue in job.sources:
        samples, coverage[venue] = _load_grid(job, venue, staging, cancel)
        if samples:
            books[venue] = samples
    if len(books) < 2:
        return counts, stats, losses
    routes = [route for route in stats if all(venue in books for venue in route)]
    for offset in range(0, len(next(iter(books.values()))), 2):
        if offset % 8192 == 0:
            check_cancel(cancel)
        current = {venue: samples[offset] for venue, samples in books.items()}
        if sum(value is not None for value in current.values()) < 2:
            continue
        counts["valid_seconds"] += 1
        delayed = {venue: samples[offset + 1] for venue, samples in books.items()}
        for route in routes:
            _score_instant(
                current, delayed, route, stats[route], losses.get(route),
                buffers.get(route) if buffers is not None else None, fees,
            )
    return counts, stats, losses


def _merge_stats(total, addition):
    for key, value in addition.items():
        if key.startswith("max_"):
            if value is not None:
                total[key] = value if total[key] is None else max(total[key], value)
        else:
            total[key] += value


def _buffer(losses):
    if not losses:
        return None
    rank = math.ceil(losses.total() * 0.99)
    for bucket in sorted(losses):
        rank -= losses[bucket]
        if rank <= 0:
            if bucket == OVERFLOW_LOSS_BIN:
                return None
            return max(MINIMUM_BUFFER_BPS, bucket / LOSS_BINS_PER_BPS)


def _run_phase(jobs, buffers, tracker, staging, cancel, fees):
    coverage = []
    markets, losses = {}, {}

    def replay(job):
        calibrated = buffers.get(job.symbol, {}) if buffers is not None else None
        return _replay_day(job, calibrated, staging, cancel, fees)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for offset in range(0, len(jobs), WORKERS):
            check_cancel(cancel)
            batch = jobs[offset:offset + WORKERS]
            for job, (counts, stats, daily_losses) in zip(batch, pool.map(replay, batch), strict=True):
                coverage.append(counts)
                market = markets.setdefault(job.symbol, {})
                for route, result in stats.items():
                    _merge_stats(market.setdefault(route, _route_stats()), result)
                for route, bins in daily_losses.items():
                    losses.setdefault(job.symbol, {}).setdefault(route, Counter()).update(bins)
                tracker.finish_job(counts, "training" if buffers is None else "holdout")
    return coverage, markets, losses


class _Progress:
    def __init__(self, callback):
        self.callback = callback
        self.jobs = []
        self.completed = self.rows = self.updates = 0

    def __call__(self, phase, **extra):
        if self.callback is None:
            return
        current = self.jobs[self.completed - 1] if self.completed else None
        pending = self.jobs[self.completed] if self.completed < len(self.jobs) else None
        total = len(self.jobs)
        percent = round(100 * self.completed / total, 1) if total else 0.0
        self.callback({
            "completed": self.completed, "total": total,
            "processed_rows": self.rows, "processed_updates": self.updates,
            "percent": min(99.9, percent) if pending else percent,
            "from_date": self.jobs[0].day.isoformat() if total else None,
            "to_date": self.jobs[-1].day.isoformat() if total else None,
            "current_date": current.day.isoformat() if current else None,
            "current_market": current.symbol + "-EUR" if current else None,
            "pending_from": pending.day.isoformat() if pending else None,
            "pending_to": self.jobs[-1].day.isoformat() if pending else None,
            "phase": phase,
            **extra,
        })

    def finish_job(self, counts, phase):
        self.completed += 1
        self.rows += counts["valid_seconds"]
        self.updates += sum(archive["updates"] for archive in counts["venues"].values())
        self(phase)


def _plan(directory, today, public_days, catalog, broad, *, full=False):
    selected = requested_venues(catalog, broad)
    available, failures = discover(selected, urlopen) if broad or catalog else ({}, {})
    if full and available:
        earliest = min((first for assets in available.values() for entries in assets.values()
                        for first, _, _ in entries), default=today)
        public_days = {day for day in public_days if day >= earliest}
    if broad:
        symbols, discovered_count = selected_symbols(catalog, available, public_days, SYMBOLS,
                                                     limit=None if full else BROAD_SYMBOL_LIMIT)
    else:
        symbols, discovered_count = SYMBOLS, None
    jobs = []
    skipped = 0
    for day in sorted(public_days | _local_days(directory, today)):
        for symbol in symbols:
            sources = {}
            for venue in selected:
                local = directory / day.isoformat() / f"{venue}-{symbol}-EUR.csv.gz"
                if local.is_file():
                    sources[venue] = local
                elif day in public_days:
                    archive_id = public_id(available, day, symbol, venue)
                    if archive_id is None and venue not in available and symbol in SYMBOLS:
                        archive_id = _fallback_id(day, symbol, venue)
                    if archive_id is not None:
                        sources[venue] = _archive_url(day, archive_id, venue)
            if len(sources) >= 2:
                jobs.append(Job(day, symbol, sources))
            elif day in public_days or sources:
                skipped += 1
    return jobs, {
        "mode": "all" if full else "broad" if broad else "recent",
        "venues": list(selected), "symbols": list(symbols),
        "metadata_url": METADATA, "metadata_errors": failures,
        "monthly_sample_days": len(public_days), "known_overlapping_symbols": discovered_count,
        "planned_market_days": len(jobs), "skipped_unpaired_market_days": skipped,
        "planned_archives": sum(len(job.sources) for job in jobs),
        "broad_symbol_limit": None if full else BROAD_SYMBOL_LIMIT,
        "broad_month_limit": 120 if full else BROAD_MONTHS,
    }


def _fees(fee_bps):
    fees = dict(TAKER_FEE)
    for venue, bps in (fee_bps or {}).items():
        venue = venue.lower()
        if venue in fees:
            value = float(bps) / 10_000
            if not 0 <= value < 1:
                raise ValueError(f"Ungültige historische Gebührenannahme für {venue}")
            fees[venue] = value
    return fees


def recover_research_staging(path: Path) -> dict:
    """Remove only staging files owned by interrupted runs and return a cleanup audit."""
    return ArchiveStaging(Path(path).resolve()).recover()


def run_research(path: Path, *, sample_months: int | None = 4, progress=None,
                 catalog=None, cancel=None, fee_bps=None, full=False) -> dict:
    """Replay Tardis EUR spot quotes and preserve the latest date exclusively for evaluation.

    Local archives use the Tardis gzip CSV schema. Place files at
    historical_quotes/YYYY-MM-DD/<venue>-COIN-EUR.csv.gz under path.
    Cancellation raises ResearchCancelled with a verified cleanup audit when possible.
    """
    now = datetime.now(timezone.utc)
    broad = full or sample_months is None
    if not broad and (type(sample_months) is not int or not 2 <= sample_months <= 90):
        raise ValueError("Mindestens 2 und höchstens 90 Monate wählen")
    path = Path(path).resolve()
    path.mkdir(parents=True, exist_ok=True)
    fees = _fees(fee_bps)
    tracker = _Progress(progress)
    staging = ArchiveStaging(path)
    tracker("discovering")
    try:
        with staging.run():
            check_cancel(cancel)
            months = 120 if full else BROAD_MONTHS if broad else sample_months
            public_days = set(_sample_days(now, months))
            tracker.jobs, scope = _plan(path / "historical_quotes", now.date(), public_days,
                                        catalog or (), broad, full=full)
            report = _train(path, tracker, scope, staging, cancel, fees)
        check_cancel(cancel)
        cleanup = staging.audit()
        report["cleanup"] = cleanup
        report["persisted"] = bool(report["holdout_ready"] and cleanup["verified"])
        if report["persisted"]:
            _save_report(path, report)
    except ResearchCancelled as exc:
        exc.cleanup = staging.audit()
        tracker("cancelled", cleanup=exc.cleanup)
        raise
    except Exception:
        tracker("failed", cleanup=staging.audit())
        raise
    tracker("complete", cleanup=cleanup)
    return report


def _train(path, tracker, scope, staging, cancel, fees):
    dates = sorted({job.day for job in tracker.jobs})
    training_dates, holdout_dates = dates[:-1], dates[-1:]
    training_jobs = [job for job in tracker.jobs if job.day in training_dates]
    holdout_jobs = [job for job in tracker.jobs if job.day in holdout_dates]
    tracker("training" if training_jobs else "holdout")
    training, train_stats, calibration = _run_phase(training_jobs, None, tracker, staging, cancel, fees)
    buffers = {
        symbol: {route: _buffer(losses) for route, losses in routes.items()}
        for symbol, routes in calibration.items()
    }
    tracker("holdout")
    holdout, holdout_stats, _ = _run_phase(holdout_jobs, buffers, tracker, staging, cancel, fees)
    coverage = training + holdout
    training_rows = sum(item["valid_seconds"] for item in training)
    holdout_rows = sum(item["valid_seconds"] for item in holdout)
    errors = [
        {"date": item["date"], "market": item["market"], "venue": venue, "message": archive["error"]}
        for item in coverage for venue, archive in item["venues"].items() if "error" in archive
    ]
    results = {}
    for symbol in sorted(train_stats.keys() | holdout_stats.keys()):
        train_routes = train_stats.get(symbol, {})
        holdout_routes = holdout_stats.get(symbol, {})
        results[symbol + "-EUR"] = {
            _route_name(route): {
                "calibrated_buffer_bps": buffers.get(symbol, {}).get(route),
                "calibration_rows": calibration.get(symbol, {}).get(route, Counter()).total(),
                "training": train_routes.get(route, _route_stats()),
                "holdout": holdout_routes.get(route, _route_stats()),
            } for route in sorted(train_routes.keys() | holdout_routes.keys())
        }
    holdout_ready = any(
        route["calibrated_buffer_bps"] is not None and route["holdout"]["sized_decision_rows"] > 0
        for market in results.values() for route in market.values()
    )
    signals = sum(route["holdout"]["signals"] for market in results.values() for route in market.values())
    positive = sum(route["holdout"]["positive_after_delay"] for market in results.values() for route in market.values())
    if not training_rows and not holdout_rows:
        evidence = "quote_replay_unavailable"
        message = "Keine synchronen historischen Geld- und Briefkurse verfügbar."
    elif errors or not holdout_ready or any(not item["valid_seconds"] for item in coverage):
        evidence = "quote_replay_partial"
        message = "Historische Geld- und Briefkurse sind nur für einen Teil des Zeitraums verfügbar."
    else:
        evidence = "quote_replay"
        message = f"Historischer Kurstest: {signals} Signale im Prüfzeitraum, davon {positive} mit positivem Abstand nach Kosten und Wartezeit."
    target = path / "research_report.json"
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "message": message,
        "evidence": evidence,
        "markets": sorted({item["market"] for item in coverage if item["valid_seconds"]}),
        "observations": training_rows + holdout_rows,
        "processed_updates": tracker.updates,
        "training_rows": training_rows,
        "holdout_rows": holdout_rows,
        "holdout_ready": holdout_ready,
        "training_dates": [day.isoformat() for day in training_dates],
        "holdout_dates": [day.isoformat() for day in holdout_dates],
        "holdout_signals": signals,
        "holdout_positive_after_delay": positive,
        "report_path": str(target),
        "results": results,
        "coverage": coverage,
        "errors": errors,
        "scope": scope,
        "method": {
            "archive_docs": TARDIS_DOCS,
            "quote_format_docs": QUOTE_DOCS,
            "fee_docs": FEE_DOCS,
            "current_taker_bps": {venue: round(fees[venue] * 10_000, 8) for venue in scope["venues"]},
            "slippage_bps_per_leg": SLIPPAGE * 10_000,
            "decision_interval_ms": SECOND // 1_000,
            "execution_check_delay_ms": DELAY // 1_000,
            "max_quote_age_ms": MAX_AGE // 1_000,
            "buy_budget_at_decision_eur": TRADE_EUR,
            "minimum_buffer_bps": MINIMUM_BUFFER_BPS,
            "calibration": "99. Perzentil der negativen Veränderung an früheren Tagen, aufgerundet in 0,1-Basispunkt-Stufen. Der letzte Tag dient ausschließlich der Prüfung.",
            "limitations": [
                "Öffentliche Archivtage liegen jeweils am Ersten des Monats. Zusätzliche volle UTC-Tage stammen aus lokalen Archiven.",
                "Die breite Suche ist auf bis zu 24 Monate und 12 EUR-Märkte begrenzt. Anbieter-Metadaten zeigen erwartete, nicht garantierte Verfügbarkeit.",
                "Gebühren sind Papierhandels-Annahmen. Ein Verlust-Perzentil über 1.000 Basispunkten liefert keinen Puffer.",
                "Höchstens zwei Markt-Tage werden parallel verarbeitet. Komprimierte Tagesarchive über 128 MiB werden übersprungen.",
                "Beobachtungen sind Marktepisoden im Sekundentakt und können aufeinanderfolgende Zustände derselben Gelegenheit enthalten.",
                "Die Auswertung nutzt sichtbare Mengen und aktuelle Gebührensätze. Der spätere Test prüft dieselbe Stückzahl erneut.",
                "Ein positives Signal zeigt eine theoretische Preisdifferenz. Kontostände, Mindestorders, Ausführungsrisiken und Wiederauffüllung sind hier unmodelliert.",
            ],
        },
    }


def _save_report(path, report):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
        temporary.replace(path / "research_report.json")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
