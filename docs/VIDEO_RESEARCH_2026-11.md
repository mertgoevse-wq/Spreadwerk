# YouTube-Recherche November 2026: KI-Trading, Prognose und Risiko

Stand 19. November 2026. Ergänzt den [100-Video-Korpus](VIDEO_RESEARCH.md) und dessen
[Aktualisierung](VIDEO_RESEARCH_REFRESH.md). Roh-Transkripte liegen unter dem ignorierten
Pfad `data/video_transcripts/`; im Repository stehen nur Auswertung, Zeitmarken und Hashes.

## Neueste ausgewählte Videos

Auswahl nach Aktualität (September–November 2026), Sichtbarkeit und Bezug zu Spreadwerk.
Aufrufzahlen sind die beim Abruf sichtbaren Werte.

| Datum | Kanal | Video | Relevanz |
|---|---|---|---|
| 07.11.2026 | AI Pathways | [How To Actually Build an AI Trading Bot With Claude (3 Hour Course)](https://www.youtube.com/watch?v=gJLKVsIqiTE) · ~97k Aufrufe | Vollständiger ALPHA-Prozess: Architektur, Regime, Backtest, Risiko, Betrieb, Anpassung |
| 12.11.2026 | CodeTrading | [AI Sentiment Analysis for Stocks: Python Backtest Experiment](https://www.youtube.com/watch?v=Tj4AMawN76U) | 15,5 Mio. Finanznachrichten, 30 Aktien, 2019–2023; frische vs. alte Nachrichten, Seen/Unseen |
| 18.06.2026 | CodeTrading | [I Built a Gold RL Trading Bot With 60% OOS Returns](https://www.youtube.com/watch?v=R4GXZKkWCcI) · ~93k Aufrufe | Reward-Design, Sliding-Window-Test, Checkpoint-Auswahl, Consistency Gate |
| 16.07.2026 | Mind Math Money | [MASTER AI Trading in 70 Minutes](https://www.youtube.com/watch?v=54i7wfbuCQA) · ~938k Aufrufe | Marktstruktur, Multi-Timeframe, Backtest gegen Buy-and-Hold, Risikomanagement |
| 09.11.2026 | Trading with DaviddTech | [The LAZIEST Way to Build an INSANE Grok Trading Bot](https://www.youtube.com/watch?v=2WRl3_yFlEs) · ~77k Aufrufe | Agenten-Research, Inkubator, Risikoprüfer, Papierphase vor Live |
| 24.08.2026 | Trading with DaviddTech | [I Built an INSANELY Profitable Claude AI Trading Bot](https://www.youtube.com/watch?v=0rzXU-BlKCg) · ~81k Aufrufe | Research → Backtest → Optimierung → kleiner Live-Test |

Der 3-Stunden-Kurs wurde vollständig maschinell geparst: **5.453 Untertitelzeilen, 79.713 Wörter,
3:07:40 Laufzeit**. Die fünf Kapitelblöcke wurden als zeitgestempelte Reintexte erzeugt und
inhaltlich gesichtet. Die übrigen neuen Transkripte (19 erfolgreich, 69.439 Wörter) wurden
vollständig geparst und thematisch gescreent. Sechs Videos boten keine englische Spur,
ein Abruf wurde vom Anbieter blockiert; diese werden später erneut versucht.

## Regeln aus den Transkripten

### 1. Regime vor Signal (3-h-Kurs, 57:42–1:10:53)

- Trendregime über die 200-Tage-Linie: darüber Aufwärtstrend, darunter Abwärtstrend.
- Volatilitätsregime separat messen (z. B. VIX über dem Jahresmedian); bei hoher Volatilität
  Positionen halbieren, nicht vergrößern.
- Strategien passend zum Regime wählen: Dip-Buy nur im Aufwärtstrend, Breakout braucht Trend;
  Mean Reversion in einem Abwärtstrend ist keine billige Einstiegsgelegenheit.
- Jede Strategie liest das Regime **vor** dem Trade (1:00:49–1:01:20).

**Umgesetzt:** `regime.py` klassifiziert kausal Trend (`up/down/range`) und Volatilität
(`calm/normal/high`) und liefert einen Größenmultiplikator. `model_live.py` blockiert neue
`BUY`-Signale gegen einen bestätigten Abwärtstrend (`regime_blocked`) und zeigt das Regime im
Schattenstatus. Tests: `tests/test_regime.py`.

### 2. Risiko zwischen Signal und Order (3-h-Kurs, 25:55–26:57, 2:07:46–2:10:06)

- Keine Order ohne Risikoprüfung; mehrere Strategien dürfen nicht gleichzeitig 100 % des
  Kapitals binden.
- Kill-Linie je Strategie: ungefähr das Doppelte des schlechtesten getesteten Drawdowns.
- Handelsfrequenz prüfen: weniger als halb so oft oder mehr als doppelt so oft wie im Test
  ist ein Prüfsignal (2:25–2:31).
- Neue Strategien nur mit Korrelation ≤ 0,6 zum Kern und zu bestehenden Strategien.

**Status:** Die 5-Gate-Schleuse und der Drawdown-Schutz existieren. Kill-Linien je Strategie,
Frequenzprüfung und Korrelationsgrenze stehen als TODO; sie brauchen eine Strategie-Registry,
nicht nur einen globalen Gate.

### 3. Backtest-Hygiene (3-h-Kurs, 1:10:53–1:49:21; Walk-Forward-Video)

- Trainingsfenster und gesperrtes Testfenster strikt trennen; nach dem Test keine Parameter
  auf denselben Daten nachjustieren.
- Den Backtester selbst mit künstlich eingepflanzter Edge testen (0,6–1,2 % mittlerer Trade
  bei 1 % Edge und 0,1 % Kosten).
- Mindestens ~50 Trades pro Jahr fordern, sonst sind hohe Trefferquoten Zufall.
- Kosten je Seite modellieren; bei täglichem Handel können ~25 % des Gewinns an Gebühren gehen.
- Walk-Forward: mehrere Fenster, Nachbarparameter müssen ebenfalls funktionieren, nicht nur
  der eine beste Wert.
- Triple-Barrier-Labeling (Gewinnschwelle, Verlustschwelle, Zeitlimit) statt nur „nächster Kurs“.

**Status:** Walk-Forward, Kosten, Stresskosten und Holdout sind vorhanden. Triple-Barrier für
die Tagesmodelle und ein expliziter Nachbarparameter-Test sind offen.

### 4. Frische Nachrichten und Sentiment (CodeTrading, 12.11.2026)

- 15,5 Mio. Schlagzeilen wurden mit einem Finanz-Sprachmodell bewertet; getestet wurde auf
  30 stark berichteten S&P-Aktien, 2019–2023.
- Entscheidend ist die Trennung in gesehene und ungesehene Daten sowie in frische und alte
  Nachrichten. Ein Sentiment-Signal verliert schnell an Wert.
- Das Video stellt die Frage, ob KI-Nachrichten eine einfache Strategie verbessern — nicht,
  ob sie allein Gewinne erzeugt.

**Umgesetzt:** `news_feed.py` liest jetzt zusätzlich Reuters Crypto und Reuters Markets über
Google-News-RSS, prüft alle 60 Sekunden und behält nur Meldungen der letzten drei Stunden.
`model_services.py` speichert High-Confidence-Labels und startet ab 30 neuen Labels automatisch
ein lokales FinBERT-Fine-Tuning; danach werden Live-Scores aus `finbert-local` erzeugt.
Das ist Modell-Destillation, kein Goldstandard — echte Kursreaktions-Labels bleiben TODO.

### 5. Reinforcement Learning (Gold-RL-Video, 18.06.2026)

- Reward-Funktion und Checkpoint-Auswahl sind entscheidender als die Netzarchitektur.
- Sliding-Window-Auswertung statt eines einzelnen Holdouts.
- Consistency Gate: Nur Modelle, die in mehreren Fenstern ähnlich gut sind, gehen weiter.
- Ein Modell mit 86 % Trainingsrendite kann out-of-sample zusammenbrechen.

**Status:** PPO/FinRL läuft im Everything-Training über die volle Historie. Ein explizites
Consistency Gate über mehrere PPO-Checkpoints ist noch nicht im Code; der Schwarm hat bereits
Holdout- und Stressprüfungen.

## Was jetzt anders ist

1. **Ein-Klick-Pipeline:** Kern-Warmup → Vollhistorie → Validierung → Schwarm → Papier → KI-Review
   → Aktivierung → Bereinigung → tiefer Archivlauf → Bericht. Der Archivlauf blockiert nicht.
2. **Regime-Gate:** Neue Long-Einstiege werden im bestätigten Abwärtstrend blockiert; die
   Positionsgröße sinkt bei hoher Volatilität.
3. **FinBERT live:** Reuters/Markt-Feeds, 60-s-Takt, automatische Label-Sammlung und
   Fine-Tuning, Nutzung des lokalen Modells für weitere Scores.
4. **Stop-Semantik:** „Training stoppen“ beendet nur den eigenen Pipeline-Zyklus, keine fremde
   Archivarbeit.
5. **Kontextkarte:** `docs/PROJECT_GRAPH.json` wird von `tools/project_graph.py` aus Modulen,
   Importen, API-Pfaden, Tests und Dokumenten erzeugt.

## Zweiter Korpus: 100 zusätzliche Kandidaten

`docs/video_research_2026_11b_manifest.csv` enthält 100 neue, nach sichtbaren Aufrufen
sortierte Kandidaten aus zwölf Suchen (AI Trading Bot 2026, FinRL, FinBERT, LightGBM,
Risiko, Walk-Forward, Arbitrage, Prognose). Spitzenreiter: „How I Develop Trading
Strategies“ (663k Aufrufe), „I made an AI learn Stock Market Patterns“ (350k). Die
Transkript-Abrufe wurden am 19. November mehrfach versucht; YouTube antwortete mit
`IpBlocked`/`NoTranscriptFound` (429). Es wird deshalb **nicht** behauptet, diese 100
seien bereits gelesen. Der nächste Abruf erfolgt nach Abkühlung der Quote mit yt-dlp und
alternativen Sprachspuren; Roh texte bleiben unter `data/video_transcripts/`.

## Grenzen

- Die Videos sind Eigenberichte; keine der gezeigten Renditen wurde unabhängig geprüft.
- Der 3-Stunden-Kurs und 19 weitere Transkripte wurden vollständig geparst; die frühere
  100er-Auswahl hatte 85 Texte, davon 6 vollständig und 25 in Passagen gelesen. „100 Videos“
  bedeutet daher Korpusabdeckung, nicht 100 vollständig gelesene Stunden.
- Sentiment aus Schlagzeilen ist kein Ersatz für Orderbuch, Latenz und Ausführung.
- Spreadwerk bleibt `PAPER_ONLY`; Modelle werden nicht automatisch in Echtgeldorders übernommen.
