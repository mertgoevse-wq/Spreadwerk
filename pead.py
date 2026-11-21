"""Post-earnings-announcement drift with a point-in-time event source.

The earnings date comes from SEC EDGAR: an 8-K filing whose item list contains
``2.02`` (results of operations and financial condition).  That is the actual
earnings release, not a later 10-Q/10-K date.  Filings are cached locally and
never revised backwards: the strategy only uses the filing date and the price
bars up to it.

The surprise proxy is the abnormal return over the three closes ending on the
filing bar (market return subtracted).  The entry is the *next* open, so the
signal bar's close is known and no same-bar fill is possible.  A positive
surprise is held for a fixed number of bars; a negative one is cash.  The last
40 % of events is read once as a holdout.

Limits are explicit: EDGAR covers US filers only, the sample is the current
large-cap catalog, and an 8-K item 2.02 is a proxy for the earnings surprise.
"""
from __future__ import annotations

import json
import math
import ssl
from bisect import bisect_left
from datetime import UTC, datetime
from collections import defaultdict
from pathlib import Path
from statistics import fmean

from probability import benjamini_hochberg, block_bootstrap_probability
from time import sleep
from urllib.request import Request, urlopen

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
USER_AGENT = "Spreadwerk PAPER_ONLY research (local desktop; no orders)"
CACHE_NAME = "earnings.json"
MAX_BYTES = 16 * 1024 * 1024
SURPRISE_WINDOW = 3
HOLD_BARS = 60
SURPRISE_THRESHOLD = 0.0
HOLDOUT_SHARE = 0.40
DEFAULT_COSTS_BPS = 20.0


class EdgarError(ValueError):
    """An EDGAR response could not be read."""


def _ssl_context():
    try:
        import certifi  # type: ignore
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # pragma: no cover
        return ssl.create_default_context()


def _get_json(url: str, *, timeout: float = 30.0):
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urlopen(request, timeout=timeout, context=_ssl_context()) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise EdgarError("EDGAR-Antwort zu groß.")
    return json.loads(raw)


def parse_tickers(payload) -> dict[str, int]:
    """Map ticker to CIK from ``company_tickers.json``."""
    out = {}
    rows = payload.values() if isinstance(payload, dict) else payload
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").strip().upper()
        try:
            cik = int(row.get("cik_str"))
        except (TypeError, ValueError):
            continue
        if ticker and cik > 0:
            out[ticker] = cik
    return out


def parse_filings(payload) -> list[dict]:
    """Extract 8-K item 2.02 events from an EDGAR submissions response."""
    try:
        recent = payload["filings"]["recent"]
        forms = recent["form"]
        dates = recent["filingDate"]
        items = recent.get("items") or [""] * len(forms)
        accessions = recent.get("accessionNumber") or [""] * len(forms)
    except (KeyError, TypeError) as exc:
        raise EdgarError("EDGAR-Antwort ohne Filings.") from exc
    if not all(len(row) == len(forms) for row in (dates, items, accessions)):
        raise EdgarError("EDGAR-Filings mit ungleichen Spalten.")
    events = []
    for index, form in enumerate(forms):
        if str(form).strip() != "8-K":
            continue
        if "2.02" not in [part.strip() for part in str(items[index]).split(",")]:
            continue
        date = str(dates[index]).strip()[:10]
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            continue
        events.append({"date": date, "form": "8-K", "items": str(items[index]),
                       "accession": str(accessions[index])})
    events.sort(key=lambda row: row["date"])
    return events


def fetch_events(symbols, *, tickers=None, submissions=None, sleep_seconds=0.15):
    """Fetch and cache 8-K 2.02 events for the requested tickers."""
    tickers = tickers or (lambda: _get_json(TICKERS_URL))
    submissions = submissions or (lambda cik: _get_json(SUBMISSIONS_URL.format(cik=cik)))
    mapping = parse_tickers(tickers())
    out, errors = {}, {}
    for symbol in symbols:
        symbol = str(symbol).upper()
        cik = mapping.get(symbol)
        if cik is None:
            errors[symbol] = "Kein CIK in company_tickers.json."
            continue
        try:
            out[symbol] = parse_filings(submissions(cik))
        except (OSError, ValueError, TypeError) as exc:
            errors[symbol] = str(exc)[:120]
        if sleep_seconds:
            sleep(sleep_seconds)
    return {"source": "sec-edgar-8k-item-2.02",
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "events": out, "errors": errors}


def load_events(data_dir) -> dict:
    try:
        return json.loads((Path(data_dir) / "global" / CACHE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"events": {}, "errors": {}, "source": None}


def save_events(data_dir, payload):
    directory = Path(data_dir) / "global"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / CACHE_NAME
    pending = target.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
    pending.replace(target)
    return target


def _stamp(day: str) -> int:
    return int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC).timestamp())


def _position(bars, stamp):
    starts = [bar.start for bar in bars]
    index = bisect_left(starts, stamp)
    return index if index < len(bars) else None


def _market_map(market_bars):
    return {datetime.fromtimestamp(bar.start, UTC).date().isoformat(): bar.close
            for bar in market_bars}


def _abnormal(bars, market, index, window):
    if index < window or bars[index - window].close <= 0:
        return None
    local = bars[index].close / bars[index - window].close - 1
    day = datetime.fromtimestamp(bars[index].start, UTC).date().isoformat()
    if day not in market:
        return None
    start_day = datetime.fromtimestamp(bars[index - window].start, UTC).date().isoformat()
    if start_day not in market or market[start_day] <= 0:
        return None
    benchmark = market[day] / market[start_day] - 1
    return local - benchmark


def event_returns(bars, events, market_bars, *, hold=HOLD_BARS,
                  costs_bps=DEFAULT_COSTS_BPS, surprise_window=SURPRISE_WINDOW):
    """One row per resolved event; entry next open, exit after ``hold`` bars."""
    market = _market_map(market_bars)
    rows = []
    for event in events:
        index = _position(bars, _stamp(event["date"]))
        if index is None:
            continue
        surprise = _abnormal(bars, market, index, surprise_window)
        entry = index + 1
        exit_ = entry + hold
        if surprise is None or entry >= len(bars) or exit_ >= len(bars):
            continue
        entry_price = bars[entry].open
        exit_price = bars[exit_].open
        if entry_price <= 0 or exit_price <= 0:
            continue
        gross = exit_price / entry_price - 1
        net = gross - 2 * costs_bps / 10_000
        # A long-only event study in a rising market must be measured against
        # the market over the same holding window, not against zero.
        order_entry = datetime.fromtimestamp(bars[entry].start, UTC).date().isoformat()
        reference_entry = datetime.fromtimestamp(bars[entry - 1].start, UTC).date().isoformat()
        exit_day = datetime.fromtimestamp(bars[exit_].start, UTC).date().isoformat()
        market_pct = (market[exit_day] / market[reference_entry] - 1
                      if market.get(reference_entry) and market.get(exit_day) else None)
        excess = net - market_pct if market_pct is not None else None
        rows.append({"date": event["date"], "index": index, "surprise": round(surprise, 6),
                     "long": surprise > SURPRISE_THRESHOLD,
                     "gross_pct": round(gross * 100, 4), "net_pct": round(net * 100, 4),
                     "market_pct": round(market_pct * 100, 4) if market_pct is not None else None,
                     "excess_pct": round(excess * 100, 4) if excess is not None else None,
                     "entry": order_entry, "reference_entry": reference_entry,
                     "exit": exit_day})
    return rows


def _metrics(rows, key="net_pct"):
    rows = [row for row in rows if row.get(key) is not None]
    if not rows:
        return None
    values = [row[key] / 100 for row in rows]
    equity, peak, drawdown = 1.0, 1.0, 0.0
    for value in values:
        equity *= 1 + value
        peak = max(equity, peak)
        drawdown = max(drawdown, 1 - equity / peak)
    return {"events": len(rows), "total_pct": round((equity - 1) * 100, 4),
            "mean_pct": round(fmean(values) * 100, 4),
            "hit_rate": round(sum(1 for value in values if value > 0) / len(values), 4),
            "max_drawdown_pct": round(drawdown * 100, 4),
            "worst_pct": round(min(values) * 100, 4)}


def drift_profile(bars, rows, *, hold=HOLD_BARS):
    """Average cumulative abnormal path after entry, for every 5th bar."""
    market = None
    profile = []
    for step in range(0, hold + 1, 5):
        values = []
        for row in rows:
            entry = row["index"] + 1 + step
            if entry >= len(bars) or bars[row["index"]].close <= 0:
                continue
            values.append(bars[entry].close / bars[row["index"]].close - 1)
        if values:
            profile.append({"bars_after_entry": step,
                            "mean_pct": round(fmean(values) * 100, 4)})
    return profile


def evaluate(symbol, bars, events, market_bars, *, hold=HOLD_BARS,
             costs_bps=DEFAULT_COSTS_BPS):
    rows = event_returns(bars, events, market_bars, hold=hold, costs_bps=costs_bps)
    long_rows = [row for row in rows if row["long"]]
    if len(long_rows) < 6:
        return {"symbol": symbol, "status": "insufficient_evidence",
                "events": len(rows), "long_events": len(long_rows),
                "reason": "Zu wenige positive Überraschungen für ein Urteil."}
    long_rows.sort(key=lambda row: row["date"])
    cut = max(1, int(len(long_rows) * (1 - HOLDOUT_SHARE)))
    selection, holdout = long_rows[:cut], long_rows[cut:]
    excess_series = [row["excess_pct"] / 100 for row in long_rows
                     if row.get("excess_pct") is not None]
    return {"symbol": symbol, "status": "ok", "mode": "PAPER_ONLY",
            "events": len(rows), "long_events": len(long_rows),
            "excess_series": excess_series,
            "probability_positive_excess": block_bootstrap_probability(
                excess_series, block=2) if len(excess_series) >= 20 else None,
            "all": _metrics(long_rows),
            "all_excess": _metrics(long_rows, "excess_pct"),
            "selection": _metrics(selection), "selection_excess": _metrics(selection, "excess_pct"),
            "holdout": _metrics(holdout), "holdout_excess": _metrics(holdout, "excess_pct"),
            "drift": drift_profile(bars, long_rows, hold=hold),
            "rows": long_rows,
            "hold_bars": hold, "costs_bps": costs_bps,
            "note": ("8-K Item 2.02 als Ereignis; Überraschung aus dem abnormalen "
                     "3-Tage-Return bis zum Filing-Close; Einstieg am nächsten Open.")}


def review(data_dir, data, world, *, symbols=None, hold=HOLD_BARS,
           costs_bps=DEFAULT_COSTS_BPS):
    cache = load_events(data_dir)
    events = cache.get("events") or {}
    market_bars = world.series("^GSPC")
    chosen = symbols or [symbol for symbol in data if symbol in events]
    rows, insufficient = [], []
    for symbol in chosen:
        entry = data.get(symbol)
        if entry is None or not events.get(symbol):
            insufficient.append(symbol)
            continue
        result = evaluate(symbol, entry[0], events[symbol], market_bars,
                          hold=hold, costs_bps=costs_bps)
        result["name"] = getattr(__import__("global_markets").BY_SYMBOL.get(symbol),
                                 "name", symbol)
        rows.append(result)
    evaluated = [row for row in rows if row["status"] == "ok"]
    holdout_positive = [row["symbol"] for row in evaluated
                        if (row["holdout_excess"] or {}).get("mean_pct", 0) > 0]
    # Events from different tickers can share a date.  Averaging within a date
    # keeps the bootstrap from treating correlated cross-sections as
    # independent observations.
    per_date = defaultdict(list)
    for row in evaluated:
        for event in row.get("rows") or ():
            if event.get("excess_pct") is not None:
                per_date[event["date"]].append(event["excess_pct"] / 100)
    cluster_series = [fmean(values) for _day, values in sorted(per_date.items())]
    probability = block_bootstrap_probability(cluster_series, block=2)
    probability_conservative = block_bootstrap_probability(cluster_series, block=10)
    p_values = [1 - (row["probability_positive_excess"]
                     if row["probability_positive_excess"] is not None else 0.0)
                for row in evaluated]
    correction = benjamini_hochberg(p_values, alpha=0.10)
    for index, row in enumerate(evaluated):
        row["q_value"] = correction["q_values"][index]
        row["fdr_significant"] = index in correction["rejected"]
        row["passed"] = bool(row["fdr_significant"]
                             and (row["all_excess"] or {}).get("mean_pct", 0) > 0
                             and (row["holdout_excess"] or {}).get("mean_pct", 0) > 0)
    pooled = {"events": len(cluster_series),
              "mean_excess_pct": round(fmean(cluster_series) * 100, 4)
              if cluster_series else None,
              "hit_rate": round(sum(1 for value in cluster_series if value > 0)
                                / len(cluster_series), 4) if cluster_series else None,
              "probability_positive": probability,
              "probability_positive_block10": probability_conservative,
              "fdr_significant": bool(correction["rejected"]),
              "overlap_warning": ("60-Tage-Fenster überlappen; der Block-Bootstrap "
                                  "mit Block 2 ist optimistisch. Block 10 ist konservativer."),
              "candidate": bool(probability is not None and probability >= 0.90
                                and cluster_series and fmean(cluster_series) > 0
                                and len(holdout_positive) > len(evaluated) / 2),
              "promotion_allowed": False}
    return {"mode": "PAPER_ONLY", "source": cache.get("source"),
            "fetched_at": cache.get("fetched_at"),
            "with_events": sum(1 for symbol in events if events[symbol]),
            "evaluated": len(evaluated), "insufficient": insufficient,
            "holdout_positive": holdout_positive,
            "pooled": pooled, "tests": correction["tests"],
            "rejected": len(correction["rejected"]),
            "passed": [row["symbol"] for row in evaluated if row["passed"]],
            "rows": rows,
            "note": ("Nur US-Filer mit 8-K Item 2.02. Kein Handel, keine "
                     "Short-Freigabe; ein positiver Holdout ist Evidenz, kein Auftrag.")}


def main():
    import argparse
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from global_markets import BY_SYMBOL, WorldMarkets
    from tools.global_backtest import prepared_dataset

    parser = argparse.ArgumentParser(description="PEAD mit SEC-8-K-Ereignissen")
    parser.add_argument("--data-dir", type=Path, default=root / "data")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--hold", type=int, default=HOLD_BARS)
    parser.add_argument("--costs", type=float, default=DEFAULT_COSTS_BPS)
    args = parser.parse_args()
    world = WorldMarkets(args.data_dir)
    data = prepared_dataset(world, min_bars=900, execution=True)
    us_symbols = [symbol for symbol in data
                  if BY_SYMBOL.get(symbol) and BY_SYMBOL[symbol].category == "Aktien USA"]
    if args.refresh:
        payload = fetch_events(us_symbols)
        save_events(args.data_dir, payload)
        print(f"{len(payload['events'])} Ticker geladen, {len(payload['errors'])} Fehler.")
    payload = review(args.data_dir, data, world, symbols=us_symbols,
                     hold=args.hold, costs_bps=args.costs)
    out = args.data_dir / "backtests" / "pead-review.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(out)
    print(f"{payload['evaluated']} Ticker auswertbar · "
          f"{len(payload['holdout_positive'])} mit positivem Holdout-Überschuss · "
          f"{len(payload['passed'])} nach FDR bestanden")
    pooled = payload["pooled"]
    print(f"  Gepoolt: {pooled['events']} Tagescluster · "
          f"Überschuss {pooled['mean_excess_pct']} % · "
          f"P(positiv) {pooled['probability_positive']} (Block 10: "
          f"{pooled['probability_positive_block10']}) · Kandidat {pooled['candidate']}")
    for row in payload["rows"][:10]:
        if row["status"] == "ok":
            print(f"  {row['symbol']:<6} {row['long_events']:>3} lange Ereignisse  "
                  f"netto {row['all']['mean_pct']:+.2f}%  "
                  f"Überschuss {(row['all_excess'] or {}).get('mean_pct', float('nan')):+.2f}%  "
                  f"Holdout-Überschuss {(row['holdout_excess'] or {}).get('mean_pct', float('nan')):+.2f}%  "
                  f"Treffer {row['all']['hit_rate']:.0%}")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
