"""Execution reality for world-market research.

A price ratio in the local currency is not the return a euro investor earns.
This module adds the missing layer before any "edge" is believed:

* convert local-currency bars into EUR with the FX rate known *before* the bar,
* use the observed trading days as the exchange calendar and report gaps,
* treat Yahoo's adjusted close as dividend-inclusive (no separate coupon),
* charge an asset-class spread plus a volume-dependent impact,
* mark the survivorship gap explicitly instead of pretending it is closed.

Nothing here places an order.  The costs are a written-down model, not a
measurement of a real fill.
"""
from __future__ import annotations

import argparse
import json
import sys
from bisect import bisect_left
from datetime import UTC, datetime
from math import sqrt
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from global_markets import BY_SYMBOL, WorldMarkets  # noqa: E402
from model_features import Bar  # noqa: E402
from walk_forward import Costs  # noqa: E402

# Half-spread in basis points by asset class.  Equity spreads widen outside the
# US mega caps; crypto venues are wider still.
SPREAD_BPS = {
    "Aktien USA": 3.0, "Aktien Europa": 6.0, "Indizes": 2.0,
    "Rohstoffe": 6.0, "Devisen": 1.0, "Krypto": 10.0,
}
# A measured calibration may replace the static table; the source stays visible.
ACTIVE_SPREAD_BPS = dict(SPREAD_BPS)
SPREAD_SOURCE = "static_model"


def use_spread_model(spreads, source):
    """Activate measured category spreads without discarding the static table."""
    global ACTIVE_SPREAD_BPS, SPREAD_SOURCE
    cleaned = {str(key): max(0.5, min(100.0, float(value)))
               for key, value in (spreads or {}).items()
               if isinstance(value, (int, float)) and not isinstance(value, bool)
               and float(value) > 0}
    if not cleaned:
        raise ValueError("Kalibrierung ohne gültige Spreads.")
    ACTIVE_SPREAD_BPS = {**SPREAD_BPS, **cleaned}
    SPREAD_SOURCE = str(source or "calibration")


def reset_spread_model():
    global ACTIVE_SPREAD_BPS, SPREAD_SOURCE
    ACTIVE_SPREAD_BPS = dict(SPREAD_BPS)
    SPREAD_SOURCE = "static_model"
FX_SYMBOL = {"USD": "EURUSD=X", "JPY": "EURJPY=X", "GBP": "EURGBP=X",
             "CHF": "EURCHF=X", "CNY": "EURCNY=X"}
# The Hong Kong dollar is pegged inside a narrow band; the Danish krone inside
# ERM II.  Using the written band midpoint avoids inventing a daily series.
PEGGED = {"HKD": ("USD", 7.80), "DKK": ("EUR", 7.46)}
# A stale rate is worse than a missing bar.  Four days covers a normal weekend
# plus a TARGET holiday; anything older is dropped instead of silently used.
MAX_RATE_AGE = 4 * 86_400
# The ECB fixes on TARGET days; Easter and Christmas produce a five-day hole.
MAX_ECB_RATE_AGE = 5 * 86_400
FEE_BPS = 10.0
IMPACT_CAP_BPS = 40.0


def _scaled(bars, factor):
    return [Bar(bar.start, bar.end, bar.open * factor, bar.high * factor,
                bar.low * factor, bar.close * factor, bar.volume) for bar in bars]


class FxConverter:
    """Convert local bars to EUR using only the previous FX close.

    With an ECB reader the euro reference fixing is the primary source for USD,
    JPY, GBP, CHF and CNY; Yahoo is the fallback and is labelled as such.  The
    ECB rate published on day ``D`` is never used for a bar dated ``D``: the
    lookup is strictly earlier, exactly like the Yahoo path.
    """

    def __init__(self, series, *, ecb=None):
        self._lookup = series
        self._ecb = ecb
        self._cache = {}
        self.sources = {}
        self._max_age = {}

    def _ecb_bars(self, currency):
        if self._ecb is None:
            return []
        payload = self._ecb.load()
        rates = (payload or {}).get("rates", {}).get(currency)
        if not rates:
            return []
        bars = []
        for day, rate in sorted(rates.items()):
            try:
                stamp = int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp())
            except ValueError:
                continue
            bars.append(Bar(stamp, stamp + 86_400, rate, rate, rate, rate, 0.0))
        return bars

    def _series(self, currency):
        if currency in self._cache:
            return self._cache[currency]
        bars = []
        if self._ecb is not None and currency in {"USD", "JPY", "GBP", "CHF", "CNY"}:
            bars = self._ecb_bars(currency)
            if bars:
                self.sources[currency] = "ecb"
                self._max_age[currency] = MAX_ECB_RATE_AGE
        if not bars:
            base = FX_SYMBOL.get(currency)
            if base and base in BY_SYMBOL:
                bars = list(self._lookup(base) or ())
                if bars:
                    self.sources[currency] = "yahoo"
            elif currency in PEGGED:
                other, factor = PEGGED[currency]
                if other == "EUR":
                    # A constant peg needs no dates; reuse any calendar below.
                    bars = []
                    self.sources[currency] = "peg_eur"
                else:
                    source = self._series(other)
                    bars = _scaled(list(source), factor) if source else []
                    if bars:
                        self.sources[currency] = f"peg_{self.sources.get(other, 'unknown')}"
                        self._max_age[currency] = self._max_age.get(other, MAX_RATE_AGE)
        self._cache[currency] = bars
        return bars

    def provenance(self):
        """Source label per currency, for the audit block."""
        return dict(sorted(self.sources.items()))

    def convert(self, bars, currency, category):
        """Return EUR bars, or ``None`` when no causal rate exists."""
        if category == "Devisen":
            return bars
        if currency == "EUR":
            return bars
        if currency in PEGGED and PEGGED[currency][0] == "EUR":
            return _scaled(bars, 1 / PEGGED[currency][1])
        rates = self._series(currency)
        if not rates:
            return None
        starts = [bar.start for bar in rates]
        out = []
        for bar in bars:
            index = bisect_left(starts, bar.start) - 1
            if index < 0:
                continue
            moment = starts[index]
            if bar.start - moment > self._max_age.get(currency, MAX_RATE_AGE):
                continue
            rate = rates[index].close
            if rate <= 0:
                continue
            out.append(Bar(bar.start, bar.end, bar.open / rate, bar.high / rate,
                           bar.low / rate, bar.close / rate, bar.volume))
        return out or None


def impact_bps(bars):
    """Square-root market-impact model on the median traded value."""
    values = [bar.close * bar.volume for bar in bars[-60:] if bar.volume > 0]
    if not values:
        return 5.0
    advanced = median(values)
    return round(min(IMPACT_CAP_BPS, max(0.5, 20.0 / sqrt(max(advanced, 1.0) / 1_000_000))), 2)


def execution_costs(info, bars):
    """Per-market Costs: fee plus half-spread plus volume impact per side."""
    spread = ACTIVE_SPREAD_BPS.get(getattr(info, "category", ""), 10.0)
    slippage = round(spread / 2 + impact_bps(bars), 2)
    return Costs(FEE_BPS, slippage)


def calendar_issues(bars, category=""):
    """Observed sessions; holidays are gaps, not invented bars.

    Crypto trades seven days a week, FX opens on Sunday evening, and equity
    exchanges close for long holidays (Nikkei at New Year).  The check flags
    unexpected sessions or a break longer than the asset class tolerates.
    """
    # Crypto trades all week; FX opens on Sunday evening.  Both legitimately
    # contain weekend bars, so the session count is seven and the weekend test
    # is not applied to them.
    sessions = 7 if category in {"Krypto", "Devisen"} else 5
    # FX has legitimate weekend bars, but a five-to-eight-day hole is a data
    # gap, not a weekend.  Keep the gap limit tight so it stays visible.
    limit_days = {"Krypto": 3, "Devisen": 3, "Indizes": 14,
                  "Aktien Europa": 14, "Aktien USA": 14}.get(category, 10)
    weekend = sum(1 for bar in bars
                  if datetime.fromtimestamp(bar.start, UTC).weekday() >= 5)
    duplicates = len(bars) - len({bar.start for bar in bars})
    gaps = [bars[index].start - bars[index - 1].start for index in range(1, len(bars))]
    max_gap = round(max(gaps) / 86_400, 1) if gaps else None
    return {"weekend_bars": weekend, "expected_sessions": sessions,
            "duplicate_days": duplicates, "max_gap_days": max_gap,
            "calendar_ok": (duplicates == 0 and (weekend == 0 or sessions == 7)
                            and (not gaps or max_gap <= limit_days))}


def audit(data, *, quality_data=None, fx=None):
    """Describe the execution assumptions for a prepared world dataset.

    ``quality_data`` holds the untouched source bars.  Calendar quality must be
    measured there, not on bars that an unavailable FX conversion removed.
    """
    rows, currencies = [], set()
    for symbol, (bars, rules) in data.items():
        info = BY_SYMBOL.get(symbol)
        if info is None:
            continue
        costs = execution_costs(info, bars)
        quality_bars = (quality_data.get(symbol, (bars, rules))[0]
                        if quality_data else bars)
        issues = calendar_issues(quality_bars, info.category)
        currencies.add(info.currency)
        rows.append({
            "symbol": symbol, "name": info.name, "category": info.category,
            "currency": info.currency,
            # FX pairs are already quoted in EUR terms; converting them again
            # would be wrong.
            "converted_to_eur": info.currency != "EUR" and info.category != "Devisen",
            "spread_bps": round(costs.slippage_bps - impact_bps(bars), 2),
            "impact_bps": impact_bps(bars),
            "round_trip_bps": round(2 * (costs.fee_bps + costs.slippage_bps), 2),
            **issues,
        })
    rows.sort(key=lambda row: row["round_trip_bps"], reverse=True)
    return {
        "markets": len(rows), "currencies": sorted(currencies),
        "highest_cost": rows[:5], "calendar_issue_count": sum(1 for row in rows if not row["calendar_ok"]),
        "dividends": "im adjustierten Yahoo-Close enthalten; kein separater Coupon",
        "survivorship_bias": True,
        "delisted_titles": "nicht im heutigen Katalog; die Long-Bias-Lücke bleibt offen",
        "fx_rule": ("EUR-Umrechnung mit dem letzten FX-Close strikt vor dem Handelsbar; "
                    "ECB höchstens 5 Kalendertage (TARGET-Feiertage), Yahoo höchstens 4; "
                    "ältere Kurse werden verworfen"),
        "fx_source": ("ECB-EXR-Referenzkurse als Primärquelle, Yahoo-FX als "
                      "gekennzeichneter Fallback"),
        "fx_max_rate_age_days": {"ecb": 5, "yahoo": 4},
        **({"fx_conversion": fx.provenance()} if fx is not None else {}),
        "cost_rule": "10 bp Gebühr + halber Spread + Square-Root-Impact je Seite",
        "spread_source": SPREAD_SOURCE,
        "active_spread_bps": dict(ACTIVE_SPREAD_BPS),
        "mode": "PAPER_ONLY", "orders": 0,
        "note": ("Kosten und FX sind ein schriftlich fixiertes Modell, kein gemessener "
                 "Fill. Delistete Titel fehlen; ein positiver Papierwert ist kein Alpha."),
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description="FX-, Kalender- und Kostenrealität der Weltmärkte")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--min-bars", type=int, default=900)
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    world = WorldMarkets(args.data_dir)
    if not args.offline and not any(world.directory.glob("*.json")):
        world.refresh(sleep_seconds=0.1)
    data = world.dataset(min_bars=args.min_bars)
    from ecb_fx import load_ecb
    from cost_calibration import apply_to_execution
    calibration = apply_to_execution(args.data_dir)
    if calibration.get("active"):
        # When this file runs as __main__, apply_to_execution's import creates a
        # second module object; activate the model on this instance as well.
        use_spread_model(calibration["spreads_bps"], calibration["source"])
    ecb = load_ecb(args.data_dir)
    if not args.offline:
        ecb.refresh()
    converter = FxConverter(world.series, ecb=ecb)
    prepared = {}
    for symbol, (bars, rules) in data.items():
        info = BY_SYMBOL.get(symbol)
        converted = (converter.convert(bars, info.currency, info.category)
                     if info else bars)
        if converted and len(converted) >= args.min_bars:
            prepared[symbol] = (converted, rules)
    report = audit(prepared, quality_data=data, fx=converter)
    report["ecb"] = ecb.status()
    report["calibration"] = {key: calibration[key] for key in
                             ("active", "source", "spreads_bps")}
    directory = args.data_dir / "backtests"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "execution-reality.json"
    pending = target.with_suffix(".tmp")
    pending.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    pending.replace(target)
    print(f"{report['markets']} Märkte · {report['calendar_issue_count']} Kalenderauffälligkeiten "
          f"· höchste Kosten:")
    for row in report["highest_cost"]:
        print(f"  {row['name'][:22]:<23}{row['currency']:<5}{row['round_trip_bps']:>7.1f} bp "
              f"· Impact {row['impact_bps']:.1f} bp · {row['max_gap_days']} T Lücke")
    print(f"Bericht: {target}")


if __name__ == "__main__":
    main()
