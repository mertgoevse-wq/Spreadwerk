# Gemeinsame Entscheidungsschicht, fairer Benchmark und Nachrichtenhistorie

Stand 20. November 2026. Alles hier ist Forschung und Papier. Kein Pfad in diesem
Dokument kann eine Börsenorder auslösen.

## 1. Gemeinsame Entscheidungsschicht (`paper_ensemble.py`)

LightGBM, LSTM, PPO und FinBERT werden in ein Signalformat gebracht:
`ModelSignal(model, direction, confidence)`. Richtungen sind `up`, `down`,
`abstain`, `unavailable`; Enthaltung und fehlendes Signal tragen **keine**
Konfidenz.

`decide(signals, risk_allowed=True)` prüft in dieser Reihenfolge:

1. **Risiko:** `risk_allowed=False` ergibt `cash` mit Grund `risk_blocked`.
2. **Technisches Votum:** nur LightGBM, LSTM und PPO zählen. Mindestens zwei
   müssen für `up` stimmen und in der Überzahl sein.
3. **Konflikt:** Stimmt ein technisches Modell mit mindestens 0,7 Konfidenz
   dagegen, wird daraus `technical_conflict` und damit Cash.
4. **Abwärtskonsens:** Zwei `down`-Stimmen ergeben Cash (`down_consensus`),
   niemals eine Short-Position.
5. **FinBERT** hat keine Stimme. Das Sentiment kann weder Konsens erzeugen noch
   einen Konsens verhindern; es wird nur mitgeführt. Ein fehlendes Signal ist
   `unavailable`, nicht `abstain`.
6. Fehlende Signale werden in kanonischer Reihenfolge als `unavailable`
   ergänzt. Doppelte Modelle, unbekannte Namen, NaN, `True` als Konfidenz und
   nackte Zeitstempel werfen `ValueError`.

**Wichtige Folge:** „Ensemble mit Nachrichten“ und „Ensemble ohne Nachrichten“
sind in dieser Schicht identisch, weil FinBERT bewusst keine Stimme hat. Eine
Nachrichtenwirkung ist damit **nicht** messbar; sie bräuchte eine eigene,
vorab festgelegte Regel. Das ist kein Fehler, sondern die dokumentierte Grenze.

## 2. Fairer Benchmark (`tools/ensemble_benchmark.py`)

Der Benchmark vergleicht auf **denselben** Entscheidungsfenstern und mit
**denselben** Roundtrip-Kosten: Ensemble, jedes Einzelmodell und Cash
(Nichtstun). Ein Sample ist ein JSON-Objekt pro Zeile:

```json
{"decision_at": "2026-01-01T00:00:00+00:00",
 "outcome_at": "2026-01-02T00:00:00+00:00",
 "signals": {"lightgbm": {"direction": "up", "confidence": 0.61},
             "lstm": {"direction": "up", "confidence": 0.7},
             "ppo": {"direction": "abstain"},
             "finbert": {"direction": "down", "confidence": 0.8}},
 "forward_return": 0.012,
 "risk_allowed": true}
```

Aufruf:

```powershell
.\.venv\Scripts\python.exe tools\ensemble_benchmark.py --input signals.jsonl `
  --cost-bps 20 --output data\models\ensemble-benchmark.json
```

Regeln:

- Fenster müssen chronologisch und überlappungsfrei sein; angrenzende Fenster
  sind erlaubt, Doppelungen und Rückwärtssprünge nicht.
- Kosten werden je Umlauf abgezogen. Ein positiver Preisabstand ist kein
  ausgeführter Umlauf.
- `status` ist `beats_baselines`, `not_better_than_baselines` oder
  `insufficient_evidence`. Zu wenige Samples, zu wenige Trades oder zu dünne
  Modellabdeckung ergeben ausdrücklich `insufficient_evidence`.
- `promotion_allowed` ist immer `false`. Ein Backtest oder Replay schaltet
  keine Orderausführung frei.

**Gemessener Ist-Zustand (20.11.2026):** Es liegen keine gespeicherten
Pro-Bar-Signale vor. Der Lauf schreibt deshalb
`data/models/ensemble-benchmark.json` mit `insufficient_evidence`,
`evidence_gaps: ["no_samples"]` und dem nächsten Schritt. Es wurde kein
Vergleich erfunden.

## 3. Nachrichtenhistorie (`news_history.py`)

Quelle: **GDELT 2.0 DOC API** (`api.gdeltproject.org`), frei, ohne Schlüssel,
dokumentiertes Limit eine Anfrage pro fünf Sekunden, maximal 250 Artikel je
Fenster. Gespeichert werden URL (kanonisch), Domain, Titel, `seen_utc`,
`fetched_at`, Quelle, Suchanfrage. Rohdaten liegen in
`data/news-history.db` und bleiben außerhalb von Git.

- **Wiederaufnahme:** Jedes Fenster steht mit Status, Trefferzahl, Duplikaten,
  Truncation und Fehler in `imports`. Ein abgeschlossenes Fenster wird
  wiederverwendet, nicht erneut geladen.
- **Deduplizierung:** kanonische URL ohne `www`, ohne abschließenden Slash.
- **Kausalität:** `articles_known_at(moment)` liefert ausschließlich Artikel mit
  `seen_utc <= moment`. Naive Zeitstempel werden abgelehnt.
- **Ehrliche Lücken:** `coverage()` meldet fehlende Monate und Monate mit
  Fehlern oder Truncation getrennt.
- **Retry:** HTTP 429/503 werden mit Backoff wiederholt; ein dauerhaft
  gedrosseltes Fenster bleibt als `error` sichtbar und stoppt den Lauf nicht
  still.

### Gemessene Abdeckung (20.11.2026)

| Monat | Fenster | ok | fehlgeschlagen | Artikel | truncated |
|---|---|---|---|---|---|
| 2021-01 | 2 | 1 | 1 | 243 | ja |
| 2022-01 | 1 | 0 | 1 | 0 | – |
| 2023-01 | 2 | 1 | 1 | 239 | ja |
| 2024-01 | 1 | 0 | 1 | 0 | – |
| 2025-01 | 2 | 1 | 1 | 245 | ja |
| 2026-01 | 1 | 0 | 1 | 0 | – |

**727 Artikel in 3 von 71 Monaten.** 65 Monate fehlen vollständig. Jeder
erfolgreiche Monat ist wegen des 250er-Deckels zusätzlich `truncated`. Die
Praxis drosselt härter als dokumentiert: bei 6 s Abstand kam jede zweite
Anfrage mit HTTP 429 zurück; mit 10 s Abstand und Backoff 25/50 s liefen
einzelne Fenster durch. Ein vollständiger Backfill 2021–2026 ist damit nicht in
einer Sitzung erreichbar (grob 2.000 Tagesfenster, jedes mit Wartezeit und
Deckel). Die tatsächliche Abdeckung ist im Bericht
`data/models/news-history-coverage.json` nachzulesen; sie ist **keine**
vollständige Historie.

### Was daraus folgt

- Nachrichten dürfen nur verwendet werden, wenn `seen_utc` belegt ist. Fehlende
  Nachrichten werden nicht als neutrale Stimmung ausgegeben.
- Wegen der dünnen Abdeckung ist jede Aussage „Nachrichten verbessern das
  Modell“ derzeit `INCONCLUSIVE`.
- Nächster Befehl für einen längeren Lauf (Stunden, nicht Minuten):

```powershell
.\.venv\Scripts\python.exe -X utf8 news_history.py --data-dir data `
  --start 2021-01-01 --end 2026-11-19 --step-days 1 --max-windows 200
```

Der Lauf ist wiederaufnehmbar; bereits erfolgreiche Fenster werden übersprungen.

## 4. Was noch fehlt, bevor das eine Strategieevidenz wäre

1. Pro-Bar-Signale aus dem Walk-Forward exportieren (LightGBM, LSTM, PPO,
   FinBERT) und als JSONL an den Benchmark übergeben.
2. Dieselben Fenster mit und ohne Nachrichten auf einer Teilstichprobe
   vergleichen, auf der die Nachrichtenabdeckung vollständig ist.
3. Kosten je Markt und Börse aus echten Quotes statt eines globalen
   Basispunktsatzes.
4. Einen finalen Holdout unangetastet lassen und erst nach dem Modellvergleich
   einmalig auswerten.
