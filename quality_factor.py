"""Point-in-time accruals/quality factor for the US large-cap slice.

The factor uses SEC company facts, not a current fundamentals screen:

* only annual 10-K facts are used;
* a fact is eligible only when its ``filed`` date is strictly before the
  portfolio month's first session;
* the latest eligible filing wins (restatements are not spliced backwards);
* accruals = (net income - operating cash flow) / assets;
* gross profitability = gross profit / assets;
* quality = gross profitability - accruals (higher is better).

The portfolio is a monthly long/short tercile, pays both legs' entry and exit
costs and an annual borrow fee on the short leg.  The final 40 % of months is
read once as a holdout.  The result is research evidence, never an order.

The data fetcher is deliberately separate from the score.  If the cache is
missing, the gate returns ``insufficient_data`` and the report names the exact
file and refresh command instead of substituting a current snapshot.

Refresh::

    python quality_factor.py --refresh --data-dir data

Only public SEC company facts are fetched; raw responses are parsed and
discarded, and only the compact derived filings are written to
``data/global/fundamentals.json`` (an ignored research cache).
"""
from __future__ import annotations

import json
import math
import ssl
from bisect import bisect_left
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean
from time import sleep

from cache_freshness import inspect_cache
from probability import block_bootstrap_probability

FUNDAMENTALS_FILE = "fundamentals.json"
COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
USER_AGENT = "Spreadwerk PAPER_ONLY research (local desktop; no orders)"
MAX_BYTES = 32 * 1024 * 1024
DEFAULT_COSTS_BPS = 20.0
DEFAULT_BORROW_BPS = 100.0
HOLDOUT_SHARE = 0.40
MIN_MONTHS = 24
MIN_SYMBOLS = 6
ANNUAL_MIN_DAYS = 300
ANNUAL_MAX_DAYS = 430
# Annual filings change rarely, but a month-old cache can still miss a new
# 10-K.  Keep the refresh obligation visible instead of trusting file mtime.
MAX_CACHE_AGE = 30 * 24 * 3600

CASH_FLOW = ("NetCashProvidedByUsedInOperatingActivities",
             "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations")
ASSETS = ("Assets",)
EQUITY = ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")
GROSS = ("GrossProfit",)
REVENUE = ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues",
           "SalesRevenueNet")
COST = ("CostOfRevenue", "CostOfGoodsAndServicesSold")


class FundamentalsError(ValueError):
    """A company-facts response or cache is malformed."""


def _ssl_context():
    try:
        import certifi  # type: ignore
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # pragma: no cover
        return ssl.create_default_context()


def _get_json(url):
    from urllib.request import Request, urlopen

    request = Request(url, headers={"User-Agent": USER_AGENT,
                                    "Accept": "application/json"})
    with urlopen(request, timeout=45, context=_ssl_context()) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise FundamentalsError("SEC-Antwort zu groß.")
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise FundamentalsError("SEC-Antwort ist kein JSON.") from exc


def _annual_rows(payload, key):
    """Annual 10-K rows of one us-gaap fact, keyed by accession."""
    units = ((payload.get("facts") or {}).get("us-gaap") or {}).get(key, {}).get("units") or {}
    rows = units.get("USD") or []
    out = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("form") != "10-K":
            continue
        start, end, filed = row.get("start"), row.get("end"), row.get("filed")
        try:
            start_day = datetime.strptime(str(start)[:10], "%Y-%m-%d").date()
            end_day = datetime.strptime(str(end)[:10], "%Y-%m-%d").date()
            filed_day = datetime.strptime(str(filed)[:10], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            continue
        if not (ANNUAL_MIN_DAYS <= (end_day - start_day).days <= ANNUAL_MAX_DAYS):
            continue
        value = row.get("val")
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(float(value)):
            continue
        accession = str(row.get("accn") or "")
        if not accession:
            continue
        out[accession] = {"value": float(value), "start": start_day,
                          "end": end_day, "filed": filed_day}
    return out


def _instant_rows(payload, key):
    units = ((payload.get("facts") or {}).get("us-gaap") or {}).get(key, {}).get("units") or {}
    rows = units.get("USD") or []
    out = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("form") != "10-K":
            continue
        try:
            end_day = datetime.strptime(str(row.get("end"))[:10], "%Y-%m-%d").date()
            filed_day = datetime.strptime(str(row.get("filed"))[:10], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            continue
        value = row.get("val")
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(float(value)):
            continue
        accession = str(row.get("accn") or "")
        if accession:
            out[accession] = {"value": float(value), "end": end_day,
                              "filed": filed_day}
    return out


def _first_available(payload, keys, instant=False):
    for key in keys:
        rows = (_instant_rows(payload, key) if instant else _annual_rows(payload, key))
        if rows:
            return key, rows
    return None, {}


def parse_companyfacts(payload, symbol):
    """Extract aligned annual filings from one SEC company-facts response."""
    if not isinstance(payload, dict):
        raise FundamentalsError("Companyfacts ist kein Objekt.")
    facts = (payload.get("facts") or {}).get("us-gaap") or {}
    if not isinstance(facts, dict) or not facts:
        raise FundamentalsError("Companyfacts ohne us-gaap-Daten.")
    net_key, net = _first_available(payload, ("NetIncomeLoss",))
    cash_key, cash = _first_available(payload, CASH_FLOW)
    assets_key, assets = _first_available(payload, ASSETS, instant=True)
    equity_key, equity = _first_available(payload, EQUITY, instant=True)
    gross_key, gross = _first_available(payload, GROSS)
    revenue_key, revenue = _first_available(payload, REVENUE)
    cost_key, cost = _first_available(payload, COST)
    if not (net and cash and assets):
        raise FundamentalsError("Nettoergebnis, Cashflow oder Bilanzsumme fehlt.")
    records = []
    for accession, net_row in net.items():
        cash_row = cash.get(accession)
        asset_row = assets.get(accession)
        if not cash_row or not asset_row:
            continue
        asset_value = asset_row["value"]
        if asset_value <= 0:
            continue
        gross_row = gross.get(accession)
        revenue_row = revenue.get(accession)
        cost_row = cost.get(accession)
        gross_value = gross_row["value"] if gross_row else None
        if gross_value is None and revenue_row and cost_row:
            gross_value = revenue_row["value"] - cost_row["value"]
        equity_row = equity.get(accession)
        records.append({
            "symbol": symbol,
            "accession": accession,
            "filed": net_row["filed"].isoformat(),
            "period_end": net_row["end"].isoformat(),
            "net_income": net_row["value"],
            "operating_cash_flow": cash_row["value"],
            "assets": asset_value,
            "equity": equity_row["value"] if equity_row else None,
            "gross_profit": gross_value,
            "revenue": revenue_row["value"] if revenue_row else None,
            "facts": {"net_income": net_key, "operating_cash_flow": cash_key,
                      "assets": assets_key, "equity": equity_key,
                      "gross_profit": gross_key or "revenue-cost",
                      "revenue": revenue_key or "", "cost": cost_key or ""},
        })
    records.sort(key=lambda row: (row["filed"], row["period_end"]))
    return records


def load_fundamentals(data_dir):
    path = Path(data_dir) / "global" / FUNDAMENTALS_FILE
    freshness = inspect_cache(path, max_age_seconds=MAX_CACHE_AGE,
                              expected_source="sec-companyfacts-10-k")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        rows = payload.get("filings") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise ValueError("filings fehlt")
        clean = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            symbol = str(row.get("symbol") or "").strip().upper()
            try:
                filed = datetime.strptime(str(row.get("filed"))[:10], "%Y-%m-%d").date()
                _period = datetime.strptime(str(row.get("period_end"))[:10], "%Y-%m-%d").date()
                assets = float(row.get("assets"))
                net = float(row.get("net_income"))
                cash = float(row.get("operating_cash_flow"))
            except (TypeError, ValueError):
                continue
            if not symbol or assets <= 0 or not all(math.isfinite(v) for v in (assets, net, cash)):
                continue
            gross = row.get("gross_profit")
            equity = row.get("equity")
            clean.append({"symbol": symbol, "filed": filed.isoformat(),
                          "period_end": str(row.get("period_end"))[:10],
                          "assets": assets, "net_income": net,
                          "operating_cash_flow": cash,
                          "gross_profit": float(gross) if isinstance(gross, (int, float))
                          and math.isfinite(float(gross)) else None,
                          "equity": float(equity) if isinstance(equity, (int, float))
                          and math.isfinite(float(equity)) else None})
        clean.sort(key=lambda row: (row["filed"], row["symbol"]))
        return {"present": bool(clean), "source": payload.get("source"),
                "rows": clean, "path": str(path), "errors": {},
                "freshness": freshness}
    except (OSError, ValueError, TypeError) as exc:
        return {"present": False, "source": None, "rows": [], "path": str(path),
                "errors": {str(path): str(exc)[:180]}, "freshness": freshness}


def _month_key(stamp):
    return datetime.fromtimestamp(stamp, UTC).strftime("%Y-%m")


def monthly_returns(bars):
    """Open-to-next-open return by calendar month, with no future bar use."""
    grouped = {}
    for bar in bars:
        grouped.setdefault(_month_key(bar.start), []).append(bar)
    months = sorted(grouped)
    out = {}
    for index in range(len(months) - 1):
        current, following = grouped[months[index]], grouped[months[index + 1]]
        try:
            entry, exit_ = current[0].open, following[0].open
        except (IndexError, AttributeError):
            continue
        if entry > 0 and exit_ > 0:
            out[months[index]] = {"return": exit_ / entry - 1,
                                  "entry": current[0].start,
                                  "exit": following[0].start}
    return out


def _score(row):
    assets = row["assets"]
    accruals = (row["net_income"] - row["operating_cash_flow"]) / assets
    gross = row["gross_profit"] / assets if row["gross_profit"] is not None else None
    if gross is None:
        return None
    return {"accruals": accruals, "gross_profitability": gross,
            "quality": gross - accruals}


def _eligible(filings, symbol, cutoff_day):
    """Latest filing strictly before the month's first session."""
    cutoff = cutoff_day.isoformat() if hasattr(cutoff_day, "isoformat") else str(cutoff_day)
    rows = [row for row in filings
            if row["symbol"] == symbol and row["filed"] < cutoff]
    return max(rows, key=lambda row: (row["filed"], row["period_end"]), default=None)


def review(data, data_dir, *, costs_bps=DEFAULT_COSTS_BPS,
           borrow_bps=DEFAULT_BORROW_BPS):
    loaded = load_fundamentals(data_dir)
    fresh = bool((loaded.get("freshness") or {}).get("fresh"))
    if not loaded["present"]:
        return {"status": "insufficient_data", "mode": "PAPER_ONLY",
                "reason": "Keine punkt-in-Zeit-Fundamentaldaten vorhanden.",
                "required_file": str(Path(data_dir) / "global" / FUNDAMENTALS_FILE),
                "refresh": "python quality_factor.py --refresh --data-dir data",
                "errors": loaded["errors"], "freshness": loaded.get("freshness"),
                "data_fresh": fresh, "promotion_allowed": False}
    by_symbol = {}
    for row in loaded["rows"]:
        by_symbol.setdefault(row["symbol"], []).append(row)
    panels = {symbol: monthly_returns(bars) for symbol, (bars, _rules) in data.items()
              if symbol in by_symbol}
    if len(panels) < MIN_SYMBOLS:
        return {"status": "insufficient_data", "mode": "PAPER_ONLY",
                "reason": f"Nur {len(panels)} Symbole mit Kurs- und Fundamentaldaten.",
                "promotion_allowed": False}
    months = sorted(set.intersection(*(set(panel) for panel in panels.values())))
    if len(months) < MIN_MONTHS:
        return {"status": "insufficient_data", "mode": "PAPER_ONLY",
                "reason": f"Nur {len(months)} gemeinsame Monate.",
                "promotion_allowed": False}
    rows = []
    for month in months:
        # Use the first session of the month from any symbol as the cutoff; the
        # filing must be public before that open.
        cutoff_day = None
        for symbol, (bars, _rules) in data.items():
            if symbol not in panels:
                continue
            candidates = [bar for bar in bars if _month_key(bar.start) == month]
            if candidates:
                cutoff_day = datetime.fromtimestamp(candidates[0].start, UTC).date()
                break
        if cutoff_day is None:
            continue
        candidates = []
        for symbol in panels:
            filing = _eligible(by_symbol[symbol], symbol, cutoff_day)
            scored = _score(filing) if filing else None
            if scored is None:
                continue
            month_return = panels[symbol].get(month)
            if month_return is None:
                continue
            candidates.append({"symbol": symbol, "month": month,
                               "return": month_return["return"], **scored,
                               "filed": filing["filed"],
                               "period_end": filing["period_end"]})
        if len(candidates) < MIN_SYMBOLS:
            continue
        ranked = sorted(candidates, key=lambda row: row["quality"], reverse=True)
        third = max(1, len(ranked) // 3)
        longs, shorts = ranked[:third], ranked[-third:]
        gross = fmean(row["return"] for row in longs) - fmean(row["return"] for row in shorts)
        cost = 4 * costs_bps / 10_000
        borrow = borrow_bps / 10_000 / 12
        net = gross - cost - borrow
        rows.append({"month": month, "symbols": len(candidates),
                     "longs": [row["symbol"] for row in longs],
                     "shorts": [row["symbol"] for row in shorts],
                     "gross_pct": round(gross * 100, 4),
                     "cost_pct": round(cost * 100, 4),
                     "borrow_pct": round(borrow * 100, 6),
                     "net_pct": round(net * 100, 4),
                     "benchmark_pct": round(fmean(row["return"] for row in candidates) * 100, 4)})
    if len(rows) < MIN_MONTHS:
        return {"status": "insufficient_data", "mode": "PAPER_ONLY",
                "reason": f"Nur {len(rows)} vollständige Faktormonate.",
                "promotion_allowed": False}
    returns = [row["net_pct"] / 100 for row in rows]
    cut = max(1, int(len(rows) * (1 - HOLDOUT_SHARE)))
    selection, holdout = rows[:cut], rows[cut:]
    def stats(part):
        if not part:
            return None
        values = [row["net_pct"] / 100 for row in part]
        equity = 1.0
        for value in values:
            equity *= 1 + value
        return {"months": len(part), "mean_pct": round(fmean(values) * 100, 4),
                "total_pct": round((equity - 1) * 100, 4),
                "hit_rate": round(sum(1 for value in values if value > 0) / len(values), 4),
                "probability_positive": block_bootstrap_probability(values, block=2)}
    selection_stats, holdout_stats = stats(selection), stats(holdout)
    all_stats = stats(rows)
    probability = all_stats["probability_positive"] if all_stats else None
    passed = bool(all_stats and all_stats["mean_pct"] > 0
                  and selection_stats and selection_stats["mean_pct"] > 0
                  and holdout_stats and holdout_stats["mean_pct"] > 0
                  and probability is not None and probability >= 0.90)
    passed = bool(passed and fresh)
    return {
        "status": "ok", "mode": "PAPER_ONLY", "source": loaded["source"],
        "freshness": loaded.get("freshness"), "data_fresh": fresh,
        "months": len(rows), "symbols": sorted(panels),
        "params": {"costs_bps_per_leg": costs_bps,
                   "short_borrow_bps_per_year": borrow_bps,
                   "portfolio": "top third long / bottom third short, monthly",
                   "fundamental_lag": "filed strictly before month's first open"},
        "metrics": all_stats, "selection": selection_stats, "holdout": holdout_stats,
        "probability_positive": probability,
        "candidate": passed, "promotion_allowed": False,
        "rows": rows,
        "note": ("Punkt-in-Zeit-SEC-10-K, jährliche Fakten; kein Restatement-"
                 "Backfill, kein Forward-Fill. 19 US-Großcaps sind eine kleine "
                 "Stichprobe, kein breites Universum."),
    }


def fetch_fundamentals(symbols, *, get_json=_get_json, sleep_seconds=0.15):
    from pead import parse_tickers

    tickers = parse_tickers(get_json(TICKERS_URL))
    filings, errors = [], {}
    for symbol in symbols:
        symbol = str(symbol).upper()
        cik = tickers.get(symbol)
        if cik is None:
            errors[symbol] = "Kein CIK."
            continue
        try:
            payload = get_json(COMPANYFACTS_URL.format(cik=cik))
            filings.extend(parse_companyfacts(payload, symbol))
        except (OSError, ValueError, TypeError) as exc:
            errors[symbol] = str(exc)[:160]
        if sleep_seconds:
            sleep(sleep_seconds)
    return {"source": "sec-companyfacts-10-k", "fetched_at":
            datetime.now(UTC).isoformat(timespec="seconds"),
            "filings": filings, "errors": errors}


def save_fundamentals(data_dir, payload):
    path = Path(data_dir) / "global" / FUNDAMENTALS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
    pending.replace(path)
    return path


def main():
    import argparse
    import sys

    root = Path(__file__).resolve().parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from global_markets import BY_SYMBOL, WorldMarkets
    from tools.global_backtest import prepared_dataset

    parser = argparse.ArgumentParser(description="Accruals/Quality-Faktor")
    parser.add_argument("--data-dir", type=Path, default=root / "data")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    world = WorldMarkets(args.data_dir)
    data = prepared_dataset(world, min_bars=900, execution=True)
    if args.refresh:
        symbols = [symbol for symbol in data
                   if BY_SYMBOL.get(symbol) and BY_SYMBOL[symbol].category == "Aktien USA"]
        payload = fetch_fundamentals(symbols)
        path = save_fundamentals(args.data_dir, payload)
        print(f"{len(payload['filings'])} Jahresfilings · "
              f"{len(payload['errors'])} Fehler · {path}")
    payload = review(data, args.data_dir)
    out = args.data_dir / "backtests" / "quality-factor.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    pending = out.with_suffix(".tmp")
    pending.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    pending.replace(out)
    print(f"{payload.get('status')} · {payload.get('months', 0)} Monate · "
          f"Kandidat {payload.get('candidate', False)}")
    print(f"Bericht: {out}")


if __name__ == "__main__":
    main()
