"""Replay public daily archives one market at a time for LightGBM."""
from mass_data import discover_plans, fetch_market
from model_data import MIN_CONTIGUOUS_BARS, contiguous_daily_bars

ARCHIVE_VENUES = ("Binance", "Bitvavo", "Bitstamp", "Coinbase")


def training_plan(symbols=None):
    discovery = discover_plans(venues=ARCHIVE_VENUES, include_historical=True, symbols=symbols)
    eligible = [plan for plan in discovery.plans if plan.rules is not None]
    eligible.sort(key=lambda plan: (plan.symbol != "BTCEUR", plan.venue, plan.symbol))
    return eligible, discovery.coverage


def training_market(plan):
    source = fetch_market(plan)
    bars = contiguous_daily_bars(source.bars)
    provenance = source.provenance
    summary = {key: provenance.get(key) for key in (
        "venue", "symbol", "source", "status", "rules_as_of", "data_sha256", "observed_start",
        "observed_end", "missing_inside_observed_days",
    )}
    summary.update(bars_read=len(source.bars), bars_used=len(bars), errors=len(provenance.get("archive_errors", ())))
    return bars if len(bars) >= MIN_CONTIGUOUS_BARS else (), source.rules, summary
