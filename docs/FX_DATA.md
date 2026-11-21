# FX-Datenqualität und EUR-Umrechnung

Stand 21. November 2026. Die fünf FX-Instrumente im Weltmarkt-Universum sind
**EUR/USD, EUR/JPY, EUR/GBP, EUR/CHF und EUR/CNY**. Ihre Yahoo-Tagesreihen haben
Lücken von 5–8 Tagen; das sind keine Wochenendbars. Der Audit meldet sie
ausdrücklich als `calendar_ok=false`.

## Aktuelle Behandlung

- **Kein Forward-Fill von Preisen.** Fehlende FX-Bars bleiben fehlend. Ein
  aufgefüllter Kurs wäre ein erfundener Fill.
- **Keine stillen alten Kurse.** Die EUR-Umrechnung nutzt den letzten FX-Close
  strikt vor dem Handelsbar, höchstens **4 Kalendertage** alt. Ältere Kurse werden
  verworfen, nicht wiederverwendet (`MAX_RATE_AGE` in `execution_reality.py`).
- **Keine Qualifikation trotz Lücke.** Ein Markt mit `data_quality="gap"` kann
  weder `qualified` noch Watchlist werden. Das steht im Weltbericht unter
  `data_quality_issues`.
- **FX als handelbares Instrument bleibt vorläufig belastet.** Die fünf Paare
  werden weiter bewertet, aber ihre Lücken sind sichtbar und blockieren eine
  Freigabe. Sie werden nicht als „sauber“ umetikettiert.

## Bessere Primärquelle: ECB-Referenzkurse

Die Europäische Zentralbank veröffentlicht an jedem TARGET-Arbeitstag gegen
**16:00 CET** Euro-Referenzkurse, unter anderem für USD, JPY, GBP, CHF und CNY:

```text
https://data-api.ecb.europa.eu/service/data/EXR/D.USD+JPY+GBP+CHF+CNY.EUR.SP00.A?format=csvdata
```

Eigenschaften:

- EUR ist Basis; der Wert ist Fremdwährung je 1 EUR.
- Keine Wochenendbars; Lücken sind TARGET-Feiertage und damit erklärbar.
- Die Rate wird erst um 16:00 CET veröffentlicht. Für einen Tagesbar am Datum D
  ist die Rate von D-1 (letzter verfügbarer Arbeitstag) zu verwenden, nicht die
  Rate von D. Das ist konservativ und vermeidet Lookahead.
- Referenzkurse sind **keine handelbaren OHLC-Kurse**. Sie eignen sich für die
  EUR-Umrechnung, nicht als Ersatz für FX-Preisbars mit High/Low für Strategien.
  Die ECB weist ausdrücklich darauf hin, dass die Kurse nicht für
  Transaktionszwecke gedacht sind.

## Migrationsplan (noch nicht verdrahtet)

1. ECB-CSV einmal täglich in `data/global/ecb-fx.json` cachen (ignored).
2. `FxConverter` primär aus diesem Cache speisen; Yahoo nur als Fallback und
   mit `source="yahoo_fallback"` kennzeichnen.
3. Die fünf FX-Paare erst wieder in die Qualifikation aufnehmen, wenn eine
   saubere OHLC-Quelle mit Handelszeiten und Lizenz vorliegt.
4. Einen Test ergänzen, der gleiche-Tag-Nutzung, Wochenend-Forward-Fill und
   Raten älter als vier Tage ablehnt.

Bis dahin gilt: **5 offene FX-Lücken, 0 stille Fills.** Das ist schlechter als
eine saubere Quelle, aber ehrlicher als ein geglätteter Backtest.
