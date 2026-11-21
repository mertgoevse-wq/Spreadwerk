# FX-Datenqualität und EUR-Umrechnung

Stand 21. November 2026. Die fünf FX-Instrumente im Weltmarkt-Universum sind
**EUR/USD, EUR/JPY, EUR/GBP, EUR/CHF und EUR/CNY**. Ihre Yahoo-Tagesreihen haben
Lücken von 5–8 Tagen; das sind keine Wochenendbars. Der Audit meldet sie
ausdrücklich als `calendar_ok=false`.

## Zwei getrennte Fragen

1. **EUR-Umrechnung:** Wie wird ein US-Aktien- oder Gold-Bar in EUR bewertet?
   Dafür ist die ECB-Referenzkurve die bessere Quelle und ist jetzt verdrahtet.
2. **FX als handelbares Instrument:** Haben EUR/USD & Co. saubere OHLC-Bars?
   Nein. Die Yahoo-Reihen bleiben lückenhaft, und ECB-Referenzkurse sind keine
   handelbaren OHLC-Kurse. Diese fünf Märkte bleiben `data_quality=gap`.

Die ECB-Integration behebt also die Umrechnung, **nicht** die Handelbarkeit der
fünf FX-Paare. Das wird im Bericht getrennt ausgewiesen.

## ECB-Integration (verdrahtet)

- **`ecb_fx.py`** lädt
  `https://data-api.ecb.europa.eu/service/data/EXR/D.USD+JPY+GBP+CHF+CNY.EUR.SP00.A?format=csvdata`
  und cached unter `data/global/ecb-fx.json` (lokal, ignoriert).
- **Lookup-Regel:** Für einen Bar am Datum `D` wird die letzte Rate **strikt
  vor** `D` verwendet. Die Rate, die am selben Tag um 16:00 CET veröffentlicht
  wird, ist für diesen Bar tabu.
- **Alter:** ECB höchstens **5 Kalendertage**. Ostern und Weihnachten erzeugen
  bei TARGET exakt 5-Tage-Lücken; ältere Kurse werden verworfen.
- **Yahoo-Fallback:** höchstens **4 Kalendertage**, weil die dortigen
  5–8-Tage-Lücken echte Datenlücken sind.
- **Quellenkennzeichnung:** `audit()["fx_conversion"]` nennt je Währung
  `ecb`, `yahoo`, `peg_eur` oder `peg_ecb`. HKD hängt über den geschriebenen
  7,80-Peg am ECB-USD.
- **Status:** `ecb.status()` meldet Abdeckung je Währung, maximalen
  Kalenderabstand und `reference_calendar_clean`. Gemessen: 7.141 Tage je
  Währung, 1999-01-04 bis 2026-11-20, maximal 5 Tage, sauber.

### Was ECB nicht ist

Die EZB weist darauf hin, dass Referenzkurse nicht für Transaktionszwecke
gedacht sind. Sie haben kein Open/High/Low, keine Handelszeiten und keine
Liquidität. Sie ersetzen weder FX-Preisbars für Strategien noch einen
Ausführungskurs.

## Aktuelle Behandlung der fünf FX-Paare

- **Kein Forward-Fill von Preisen.** Fehlende FX-Bars bleiben fehlend.
- **Keine stillen alten Kurse.** Ältere Raten werden verworfen.
- **Keine Qualifikation trotz Lücke.** `data_quality="gap"` blockiert
  `qualified` und Watchlist.
- **FX als handelbares Instrument bleibt vorläufig belastet.** Die fünf Paare
  werden weiter bewertet, aber ihre Lücken sind sichtbar.

## Offen

1. Eine saubere OHLC-Quelle mit Handelszeiten und Lizenz für die fünf Paare
   beschaffen (z. B. ein Broker-/Venue-Feed). Erst dann dürfen sie wieder in
   die Qualifikation.
2. Die ECB-URL wird derzeit ohne `startPeriod` geladen; der Cache enthält die
   volle Historie. Ein inkrementeller Abruf wäre billiger, ist aber nicht
   nötig, solange die Datei klein bleibt.
3. Ein Test für den 5-Tage-TARGET-Fall ist vorhanden
   (`tests/test_ecb_fx.py`). Der 4-Tage-Yahoo-Fall bleibt ebenfalls getestet.

Bis dahin gilt: **5 offene FX-Preisreihen, 0 stille Fills, saubere
EUR-Umrechnung.**
