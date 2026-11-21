# Spreadwerk · Roadmap-Stand 21. November 2026

Die zehn Schritte sind abgearbeitet, soweit sie ohne neue Datenquelle, Kalenderzeit
oder Governance-Freigabe belastbar sind. „Fertig“ heißt: Code, Test und ein
gemessener Bericht liegen vor – **nicht**, dass ein Handelsvorteil bewiesen ist.

| # | Schritt | Status | Messung / Grenze |
|---:|---|---|---|
| 1 | Ausführungs- und Kostenrealität | **Fertig, FX-Quelle offen** | `execution_reality.py`: EUR-Umrechnung zum Vortagesschluss, Spread/Impact, Kalender, Dividenden-/Survivorship-Flags. 56 Märkte, 5 FX-Datenlücken (5–8 Tage) bleiben sichtbar; `data_quality=gap` blockiert die Qualifikation, FX-Kurse älter als 4 Tage werden verworfen. ECB-EXR ist als sauberere Primärquelle dokumentiert, aber noch nicht verdrahtet ([FX_DATA](FX_DATA.md)). |
| 2 | Meta-Labeling-Kosten-Gate | **Fertig, negativ** | `meta_labeling.py`: 5/56 Familien verbessert, 40 ohne genug Labels; Basis 1.662,40 € → Gate 1.382,21 €. Keine Freigabe. |
| 3 | Session-Lead-Lag + ML pro Markt | **Fertig als kausale Messung** | Gap 44,8–72,1 % Treffer, handelbarer Intraday-Teil 46,8–54,6 %, nach Kosten 0 bestanden. Keine ML-pro-Markt-Behauptung. |
| 4 | Regime-/Vol-Overlay + Ensemble | **Overlay fertig, Ensemble unverändert** | 10-%-Volziel: 14,19 % vs. Basis 14,31 %, DD unverändert 10,7 %; 6 % → 7,67 %, 4 % → −2,58 %. Half-Kelly: 7,30 % / DD 5,5 %. Das bestehende Ensemble bleibt Prüfnetz ohne Orderrecht. |
| 5 | Survivorship-freies Universum | **Blockiert** | Keine delisteten Titel oder lizenzkonforme Quelle. Der Long-Bias ist im Bericht ausgewiesen. |
| 6 | 6–12-Monats-Papier-Vorwärtstest | **Blockiert durch Kalenderzeit** | Der Dienst läuft im Papierbetrieb, aber ein Vorwärtstest über Monate ist nicht simulierbar. |
| 7 | Portfolio-Risiko (Korrelationscaps, DD-Stopp, fractional Kelly) | **Fertig, kein Vorteil** | `bot_sizing.py` deckelt Korrelation und Marginal-Sharpe; `regime_overlay.py` prüft DD-Stopp und Half-Kelly. Kelly halbiert den DD, kostet aber über die Hälfte der Rendite. |
| 8 | News/FinBERT-Gate pro Markt | **Blockiert** | Keine marktspezifischen Labels; FinBERT bleibt BTC-/Schlagzeilen-basiert. |
| 9 | 5-Gate-Neuschnitt | **Bewusst nicht geändert** | Kein Kandidat für die Schleuse; Lockerung ohne Evidenz wäre das Gegenteil von Risikomanagement. |
| 10 | Erklärschicht + Monatsbericht | **Fertig** | `explain.py` und `tools/monthly_report.py` (siehe `data/reports/monthly-2026-11.md`). |

## Prüfkette

1. **Auswahl:** nur die ersten N−1 Folds. `qualified`, `best`, `families` und die
   Beobachtungsliste entstehen ausschließlich dort.
2. **Holdout:** der letzte Fold wird separat gelesen. `tests/test_global_backtest_selection.py`
   beweist, dass eine Holdout-Änderung die Qualifikation nicht beeinflusst.
3. **Kosten:** marktspezifische Gebühr, Slippage, Spread und Impact; Stress-Fold mit
   doppelten Kosten.
4. **Reproduzierbarkeit:** `bot_sizing` fällt von Live-Roster über den anchored Bericht
   auf `docs/bot_roster_snapshot.json` zurück. Die Karte nennt die Quelle.
5. **Erklärung:** `explain.py` nennt den blockierenden Grund; „kein Trade“ ist ein
   gültiges Ergebnis.

## Nächste belastbare Schritte

- Delistete Titel beschaffen, erst dann Schritt 5 als „fertig“ bezeichnen.
- Einen Papier-Vorwärtstest mit festem Startdatum und mindestens 30 Umläufen je Politik
  laufen lassen; bis dahin bleibt Schritt 6 offen.
- Marktspezifische News-Labels nur mit einer Quelle aufbauen, die Zeitstempel und
  Handelszeiten je Markt sauber liefert.
- Die 5-Gate-Schleuse erst neu schneiden, wenn ein Kandidat alle bisherigen Gates
  besteht. Kein Gate wird gelockert, um einen Kandidaten durchzulassen.
