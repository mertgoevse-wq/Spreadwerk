"""Offline BTC/EUR model experiment with one public day of top-of-book quotes."""

import argparse
import json
from dataclasses import asdict
from datetime import UTC, date, datetime, time, timedelta
from itertools import groupby
from pathlib import Path

from model_data import symbol_rules
from model_features import FEATURES, Bar
from model_portfolio import Risk
from research import QUOTE_DOCS, SECOND, _archive, _archive_url, _quote_events
from research_staging import ArchiveStaging
from strategy_lab import atomic_write, evaluate, iso

DEFAULT_DAY = date(2026, 7, 1)
PROFILE = {"seconds": 60, "horizon": 4}
PROFILE_NAME = "crypto_orderbook_1m"
MIN_BARS = 250


def minute_bars(events):
    """Summarize each minute with a valid observed book, in arrival order."""
    seconds = PROFILE["seconds"]
    for minute, group in groupby(events, key=lambda event: event[0] // (seconds * SECOND)):
        count = 0
        spread = imbalance = 0.0
        for _, book in group:
            if book is None:
                continue
            ask, bid, ask_size, bid_size = book
            close = bid + (ask - bid) / 2
            if count == 0:
                opening = high = low = close
            high = max(high, close)
            low = min(low, close)
            spread += (ask - bid) / close * 10_000
            imbalance += (bid_size - ask_size) / (bid_size + ask_size)
            count += 1
        if count:
            start = minute * seconds
            yield Bar(start, start + seconds, opening, high, low, close, float(count),
                      spread / count, imbalance / count)


def contiguous_bars(bars):
    """Select the longest uninterrupted span, with the earliest span winning ties."""
    spans = groupby(enumerate(bars), key=lambda item: item[1].start - item[0] * PROFILE["seconds"])
    return max(([bar for _, bar in entries] for _, entries in spans), key=len, default=[])


def run(data_dir: Path, day: date = DEFAULT_DAY):
    if day.day != 1 or day >= datetime.now(UTC).date():
        raise ValueError("Einen vergangenen Monatsersten (UTC) für das öffentliche Archiv angeben.")
    start = int(datetime.combine(day, time(), UTC).timestamp())
    end = int(datetime.combine(day + timedelta(days=1), time(), UTC).timestamp())
    source = _archive_url(day, "BTCEUR", "binance")
    counts = {"updates": 0, "invalid_books": 0}
    data_dir.mkdir(parents=True, exist_ok=True)
    staging = ArchiveStaging(data_dir)
    with staging.run(), _archive(source, staging, None) as stream:
        events = _quote_events(stream, "binance", "BTC", start * SECOND, end * SECOND, counts, None)
        bars = list(minute_bars(events))
    cleanup = staging.audit()
    if not cleanup["verified"]:
        raise RuntimeError(f"Die Löschung des Kursarchivs wurde nicht bestätigt: {cleanup}")

    selection = contiguous_bars(bars)
    if len(selection) < MIN_BARS:
        raise ValueError(f"Nur {len(selection)} zusammenhängende Minuten mit gültigem Orderbuch. Mindestens {MIN_BARS} nötig.")
    rules = symbol_rules("BTCEUR")
    output = data_dir / "models"
    output.mkdir(exist_ok=True)
    result = evaluate(selection, rules, PROFILE, output, name="BTCEUR")
    report = {
        "status": "complete",
        "mode": "RESEARCH_ONLY",
        "profile": PROFILE_NAME,
        "ts": iso(datetime.now(UTC).timestamp()),
        "source": {"archive_date_utc": day.isoformat(), "url": source, "schema": QUOTE_DOCS,
                   "scope": "Binance Spot BTC/EUR, best bid and ask with displayed size"},
        "aggregation": {
            "seconds": PROFILE["seconds"], "horizon_bars": PROFILE["horizon"], "clock": "local_timestamp (UTC)",
            "price": "OHLC of observed mids", "spread": "unweighted mean of quote spreads in basis points",
            "imbalance": "unweighted mean of (bid size - ask size) / (bid size + ask size)",
            "volume_proxy": "valid quote update count; no traded volume", "gap_fill": False,
            "selection": "longest contiguous span with valid books, earliest if tied",
        },
        "coverage": {
            "total_quote_updates": counts["updates"],
            "valid_quote_updates": counts["updates"] - counts["invalid_books"],
            "invalid_quote_updates": counts["invalid_books"],
            "observed_minutes": len(bars),
            "missing_minutes": (end - start) // PROFILE["seconds"] - len(bars),
            "selected_minutes": len(selection),
            "selected_from": iso(selection[0].start), "selected_until": iso(selection[-1].end),
        },
        "rules": rules,
        "order_limits_basis": "Binance public exchangeInfo at run time",
        "cleanup": cleanup,
        "features": list(FEATURES),
        "risk": asdict(Risk()),
        "initial_eur": 25,
        "markets": [result],
        "qualified": result["qualified"],
        "assumptions": (
            "Ein öffentlicher Kalendertag und die beste Geld-/Briefseite. "
            "Signale werden auf Schlusskursbasis berechnet und mit modellierten Kosten "
            "zum nächsten Mittelpunkt-Eröffnungskurs simuliert. "
            "Historische Marktregeln, Warteschlangenposition und tatsächliche Fills sind nicht nachgebildet."
        ),
    }
    atomic_write(output / f"{PROFILE_NAME}.json", json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return report


def main():
    parser = argparse.ArgumentParser(description="Historisches BTC/EUR-Orderbuch auf Minutenbasis auswerten")
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parent / "data")
    parser.add_argument("--date", type=date.fromisoformat, default=DEFAULT_DAY, help="Öffentlicher Monatserster in UTC")
    args = parser.parse_args()
    report = run(args.data_dir, args.date)
    fields = ("status", "profile", "qualified", "coverage", "cleanup")
    print(json.dumps({key: report[key] for key in fields}), flush=True)


if __name__ == "__main__":
    main()
