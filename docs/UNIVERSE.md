# Survivorship-freies Universum

Stand 21. November 2026.

Ein Backtest über den heutigen Katalog enthält nur Titel, die heute noch
notiert sind. Bankrotte, Übernahmen und Delistings fehlen. Dieser Long-Bias
lässt Momentum- und Trendstrategien systematisch besser aussehen. Das Projekt
behebt ihn nicht durch eine Formel, sondern durch ein prüfbares Register.

## Was implementiert ist

- **`survivorship.py`**: Punkt-in-Zeit-Universum, Delisted-Register,
  CSV-Import, Coverage-Bericht.
- **`tools/universe_audit.py`**: schreibt `data/backtests/universe-audit.json`.
- **Registerformat** (`data/global/delisted.json`, lokal und ignoriert):

```json
{
  "as_of": "2026-11-21",
  "source": "lizenzierte Delisting-Quelle",
  "titles": [
    {"symbol": "TWTR", "name": "Twitter", "first_trade": "2013-11-07",
     "last_trade": "2022-10-27", "reason": "acquisition"}
  ]
}
```

- **CSV-Import**: Spalten `symbol,name,first_trade,last_trade,reason`;
  `survivorship.import_csv(text)` prüft Pflichtfelder, Datumsreihenfolge und
  Duplikate. Ungültige Zeilen werden gezählt, nicht still übernommen.

## Was tatsächlich beschafft wurde

**Nichts.** Zwei freie Wege wurden geprüft und sind gescheitert:

| Quelle | Versuch | Ergebnis |
|---|---|---|
| Yahoo Finance | `TWTR`, `ATVI`, `SIVB`, `FRC` über die Chart-API | HTTP 404, keine Historie |
| Stooq | `twtr.us`, `atvi.us` als CSV | JavaScript-Prüfung statt Daten |

Eine lizenzkonforme Delisting-Historie ist nicht kostenlos verfügbar. Deshalb:

- `delisted_registered = 0`
- `survivorship_complete = false`
- `missing_bars = []` (es ist nichts eingetragen, also fehlt auch nichts)
- Der Bericht nennt ausdrücklich den Long-Bias der Aktien- und Indexreihen.

## Wie es weitergeht

1. Eine lizenzierte Quelle beschaffen (z. B. CRSP, Compustat, Refinitiv oder
   ein kommerzieller Delisting-Feed) und als CSV exportieren.
2. `import_csv` ausführen und das Ergebnis nach
   `data/global/delisted.json` schreiben.
3. Die Kursreihen der delisteten Titel unter `data/global/` ablegen; das
   Register allein beweist nur, dass ein Titel fehlt.
4. `tools/universe_audit.py` erneut laufen lassen. Erst wenn
   `missing_bars=[]` und die Coverage dokumentiert ist, darf ein Bericht
   „survivorship-frei“ sagen.

Bis dahin gilt: **Long-Bias bleibt offen.** Kein Report behauptet das
Gegenteil.
