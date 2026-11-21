# Spreadwerk: vom Backtest zum belastbaren Papierbetrieb

Stand 21. November 2026. Das ist kein Versprechen auf Profit. Es ist die Reihenfolge,
in der ein negatives oder unklares Ergebnis sauber in ein prüfbares Ergebnis
verwandelt wird.

## Ausgangslage

- 56 Märkte, **0 nach FDR qualifiziert, 0 Watchlist, 0 bestandene Holdouts**.
- Anchored 10 Jahre: **+14,31 %** gegen passiv **+221,58 %**; P(Edge) **0,0**.
- Meta-Gate verschlechtert den Gesamtertrag; Session-Lead-Lag besteht nach Kosten
  nicht; das Vol-Overlay senkt die Rendite ohne DD-Vorteil.
- Deshalb: **kein Echtgeld, keine Ausweitung der Strategiensuche auf denselben Daten.**

## Reihenfolge

### 0. Einfrieren (heute)

Datenstand, Universe, Kostenmodell und Auswahlregel fixieren. Keine neue Familie
auf denselben Folds testen, ohne die Multiple-Testing-Korrektur zu erhöhen.
Prüfen: `python -m unittest discover -s tests` und
`tools/global_backtest.py --offline`.

### 1. Kausalität und Daten (Woche 1)

- `ml4t-lookahead-bias`, `ml4t-data-leakage`,
  `lookahead-bias-detection-methodology`
- `ml4t-survivorship-bias`, `ml4t-define-universe`, `ml4t-calendar-ops`
- `ml4t-point-in-time`

Konkret: Truncation-Test und Future-Corruption-Test laufen lassen
(`tests/test_strategy_lookahead.py`). FX-Lücken nicht glätten. Delistete Titel
weiter als offene Lücke ausweisen, bis eine echte Quelle vorhanden ist.

### 2. Eine Hypothese, nicht zwölf (Woche 1–2)

Wähle **eine** Familie und **ein** Universum, zum Beispiel Trendfolge auf liquiden
Indizes. Schreibe vor dem Lauf fest: Familie, Märkte, Kosten, Fold-Grenzen,
Mindestzahl Umläufe, Abbruchkriterium. Die Auswahl läuft nur auf den ersten
N−1 Folds; der letzte Fold bleibt bis zur einmaligen Holdout-Prüfung zu.

### 3. Ausführung und Kosten (Woche 2–3)

- `ml4t-transaction-costs`, `ml4t-cost-model`,
  `backtesting-engine-selection-and-known-bugs`

Konkret: `execution_reality.py` und `tests/test_execution_reality.py`. Jede
Strategie muss den Stress-Fold mit doppelten Kosten überleben. Ein Fill ist erst
dann ein Fill, wenn Ausführungszeitpunkt, Spread und Impact modelliert sind.

### 4. Validierung und Authentizität (Woche 3–4)

- `ml4t-walk-forward-cv`, `ml4t-backtest-overfitting`,
  `ml4t-deflated-sharpe`, `ml4t-sensitivity-analysis`
- `backtest-result-authenticity-audit`, `ml4t-model-validation`

Konkret: `tools/anchored_walk_forward.py`, `tools/global_backtest.py`,
`tests/test_global_backtest_selection.py`. Kein Kandidat ohne bestandenen Holdout.
Parameter-Nachbarschaft muss ebenfalls funktionieren; sonst ist es eine Spitze,
keine Kante.

### 5. Training gezielt, nicht als Knopf (Woche 4+)

- `ml4t-meta-labels`, `ml4t-triple-barrier`

1. **FinBERT**: zuerst marktspezifische, zeitgestempelte Labels mit 30-Minuten-
   Reaktion und Point-in-Time-News. Ohne diese Labels bleibt FinBERT ein
   Schlagzeilen-Filter, kein Marktmodell.
2. **LightGBM**: nur als Meta-Label-Gate auf einer bereits positiven Primärfamilie.
   Bei zu wenigen aufgelösten Labels: `insufficient_evidence`, kein Gate.
3. **LSTM/PPO**: erst trainieren, wenn der einfache LightGBM-Baseline nach Kosten
   und Holdout einen Zusatznutzen zeigt. Nicht alle Modelle standardmäßig starten.
4. Jeder Lauf bekommt `run_id`, Datenbereich, Kosten, Seed und Reportpfad.

### 6. Papier-Vorwärtstest (Monat 1–6)

- `paper-trading-and-forward-test-protocol`,
  `live-vs-backtest-drift-monitoring`, `ml4t-position-sizing`,
  `ml4t-risk-metrics`, `monte-carlo-trade-resampling-and-drawdown-distribution`

Fester Startzeitpunkt, feste Politik, mindestens **30 vollständige Umläufe je
Politik**, Vergleich gegen Cash und passives Halten. Monatlicher Bericht aus
`tools/monthly_report.py`. Stop-Regeln vorher festlegen: Drawdown-Grenze,
Unterschreiten der Passiv-Baseline über drei Monate, Datenlücken.

### 7. Entscheidung (Monat 6–12)

- `reproducibility-and-experiment-tracking`, `ml4t-model-validation`

Echtgeld erst, wenn alle fünf Gates objektiv bestanden sind, die 5-Gate-Schleuse
unverändert ist und ein schriftlicher Vorwärtstest vorliegt. Bis dahin bleibt
`PAPER_ONLY`. „Profitabel“ ist ein Ergebnis der Prüfkette, kein Schalter.

## Was jetzt nicht hilft

- Mehr Strategien auf denselben 56 Märkten suchen.
- Den Holdout für die Auswahl öffnen.
- Ein Modell trainieren, dessen Labels nicht point-in-time sind.
- Den Drawdown mit mehr Kelly oder mehr Hebeln „reparieren“.
- Einen positiven Backtest als ausgeführten Umlauf bezeichnen.

## Konkrete Befehle

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -X utf8 tools\global_backtest.py --offline
.\.venv\Scripts\python.exe -X utf8 tools\anchored_walk_forward.py --offline
.\.venv\Scripts\python.exe -X utf8 execution_reality.py --offline
.\.venv\Scripts\python.exe -X utf8 meta_labeling.py
.\.venv\Scripts\python.exe -X utf8 tools\monthly_report.py
```

Die vollständige Skill-Reihenfolge steht in
[`.agents/skills/README.md`](../.agents/skills/README.md).
