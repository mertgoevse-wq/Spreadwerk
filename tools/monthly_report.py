"""One honest monthly page: what ran, what it earned, why nothing traded.

The report only reads generated JSON.  It never recommends a trade and never
turns a paper result into a live signal.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _read(path):
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _money(value):
    return f"{value:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def _num(value, digits=3):
    return f"{value:.{digits}f}".replace(".", ",")


def _pct(value, digits=2, sign=False):
    pattern = "+." if sign else "."
    return f"{value:{pattern}{digits}f} %".replace(".", ",")


def build(month, *, anchored=None, world=None, meta=None, overlay=None, leadlag=None,
          execution=None, explanations=()):
    lines = [f"# Spreadwerk Monatsbericht {month}", "",
             f"Erzeugt: {datetime.now(UTC).date().isoformat()} · Modus **PAPER_ONLY**", "",
             "Kein Ergebnis dieser Seite ist eine Echtgeldorder oder eine Kaufempfehlung.", ""]
    if anchored:
        portfolio = anchored.get("portfolio") or {}
        passive = portfolio.get("passive") or {}
        lines += ["## Anchored-Portfolio", "",
                  f"- Rendite: **{_pct(portfolio.get('total_pct', 0), sign=True)}**, "
                  f"CAGR {_pct(portfolio.get('cagr_pct', 0), sign=True)}, "
                  f"Drawdown {_pct(portfolio.get('max_drawdown_pct', 0), digits=1)}",
                  f"- P(positiv) {_num(portfolio.get('probability_positive', 0))} · "
                  f"P(Edge) gegen Passiv {_num(portfolio.get('probability_edge_vs_passive', 0))}",
                  f"- Passiv: {_pct(passive.get('total_pct', 0), sign=True)}, "
                  f"CAGR {_pct(passive.get('cagr_pct', 0), sign=True)}", ""]
        months = portfolio.get("monthly") or []
        if months:
            last = months[-1]
            lines += [f"Letzter Monat **{last.get('month')}**: "
                      f"Strategie {_pct(last.get('strategy', 0) * 100, sign=True)}, "
                      f"Passiv {_pct(last.get('passive', 0) * 100, sign=True)}.", ""]
    if world:
        lines += ["## Weltmarkt-Auswahl", "",
                  f"- {world.get('evaluated')} Märkte, **{len(world.get('qualified') or [])}** "
                  f"nach FDR qualifiziert, {len(world.get('watchlist') or [])} auf der Beobachtungsliste.",
                  f"- Auswahl nur auf {world.get('selection_folds')} Folds; der letzte Fold erscheint "
                  f"nur im Holdout-Block.",
                  f"- Holdout-Kandidaten: {', '.join(world.get('holdout_candidates') or []) or '–'}; "
                  f"bestanden: {', '.join(world.get('holdout_passed') or []) or '–'}."]
        execution = execution or world.get("execution")
        if execution:
            lines += [f"- Ausführung: {execution.get('calendar_issue_count', 0)} "
                      f"Kalenderauffälligkeiten, FX-Regel „{execution.get('fx_rule')}“.",
                      f"- Survivorship-Lücke: {execution.get('delisted_titles')}."]
        lines.append("")
    if meta:
        lines += ["## Meta-Labeling-Kosten-Gate", "",
                  f"- {meta.get('families')} Familien geprüft, **{meta.get('improved')}** verbessert, "
                  f"{len(meta.get('insufficient') or [])} ohne genug aufgelöste Labels.",
                  f"- Summe Basis {_money(meta.get('base_ending_eur', 0))} · "
                  f"Gate {_money(meta.get('gated_ending_eur', 0))}.", ""]
    if overlay:
        lines += ["## Risiko-Overlay", "",
                  f"- Basis {_pct(overlay.get('base', {}).get('total_pct', 0), sign=True)} / "
                  f"DD {_pct(overlay.get('base', {}).get('max_drawdown_pct', 0), digits=1)}",
                  f"- Volatilitätsziel {_pct(overlay.get('overlay', {}).get('total_pct', 0), sign=True)} / "
                  f"DD {_pct(overlay.get('overlay', {}).get('max_drawdown_pct', 0), digits=1)}, "
                  f"Ø-Exposition {_num(overlay.get('average_scale', 0), digits=2)}",
                  f"- Fractional Kelly {_pct(overlay.get('kelly', {}).get('total_pct', 0), sign=True)} / "
                  f"DD {_pct(overlay.get('kelly', {}).get('max_drawdown_pct', 0), digits=1)}", ""]
    if leadlag:
        lines += ["## Session-Lead-Lag", "",
                  f"- {len(leadlag.get('rows') or [])} Märkte geprüft, "
                  f"**{len(leadlag.get('passed') or [])}** nach FDR und Kosten bestanden.",
                  "- Der Gap ist informativ, aber am Open nicht handelbar; gemessen wird der "
                  "handelbare Open-to-Close-Teil.", ""]
    if explanations:
        lines += ["## Warum kein Trade", ""]
        for row in explanations:
            blocked = ", ".join(row.get("blocked_by") or ()) or "kein Blocker"
            lines.append(f"- **{row.get('name', row.get('symbol'))}** "
                         f"({row.get('family')}): {blocked}.")
            for reason in (row.get("reasons") or [])[:2]:
                lines.append(f"  - {reason}")
        lines.append("")
    lines += ["## Grenzen", "",
              "- Alle Zahlen sind Papier- und Forschungsrechnungen, keine Ausführung.",
              "- Kosten, FX und Kalender sind ein schriftlich fixiertes Modell.",
              "- Ein positiver historischer Pfad ist kein Versprechen.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Monatsbericht aus den vorhandenen Berichten")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--month", default=datetime.now(UTC).strftime("%Y-%m"))
    args = parser.parse_args()
    backtests = args.data_dir / "backtests"
    anchored = _read(backtests / "anchored-latest.json")
    world = _read(backtests / "world-latest.json")
    meta = _read(backtests / "meta-label-gate.json")
    overlay = _read(backtests / "regime-overlay.json")
    leadlag = _read(backtests / "session-leadlag.json")
    execution = _read(backtests / "execution-reality.json")
    explanations = []
    try:
        from execution_reality import execution_costs
        from explain import explain
        from global_markets import BY_SYMBOL, WorldMarkets
        from tools.global_backtest import prepared_dataset
        data = prepared_dataset(WorldMarkets(args.data_dir), min_bars=900, execution=True)
        candidates = (world or {}).get("holdout_candidates") or (world or {}).get("watchlist") or []
        selected = {row["symbol"]: row["best"]["family"] for row in (world or {}).get("markets", ())}
        for symbol in candidates[:4]:
            if symbol not in data or symbol not in selected:
                continue
            info = BY_SYMBOL.get(symbol)
            costs = execution_costs(info, data[symbol][0]) if info else None
            row = explain(data[symbol][0], selected[symbol], costs=costs)
            explanations.append({"symbol": symbol, "name": info.name if info else symbol,
                                 "family": selected[symbol], **row})
    except (ImportError, OSError, ValueError, KeyError):
        explanations = []
    text = build(args.month, anchored=anchored, world=world, meta=meta, overlay=overlay,
                 leadlag=leadlag, execution=execution, explanations=explanations)
    directory = args.data_dir / "reports"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"monthly-{args.month}.md"
    target.write_text(text, encoding="utf-8")
    print(text)
    print(f"\nBericht: {target}")


if __name__ == "__main__":
    main()
