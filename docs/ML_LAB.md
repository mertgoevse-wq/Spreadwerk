# Modelllabor, Trainings-Register & Schutzschleuse

Spreadwerk kombiniert eine schnelle Kurs-Pipeline für Spielgeld mit einem einheitlichen CPU-Modelllabor für **LightGBM**, **PyTorch LSTM + scikit-learn**, **FinRL / PPO**, **Orderbuch-Mikrostruktur (1m & 1s)** und **FinBERT**. Ein lokales Sprachmodell (`fast_decision`) erklärt den Status, während ein zugeordneter Cloud-/Gateway-Trainer (`trainer`) das Trainings-Register bewertet (`KEEP_PAPER`, `TUNE_FEATURES`, `LOWER_RISK`). Alle Börsenanbindungen verwenden ausschließlich öffentliche Marktdaten (`PAPER_ONLY`). Die theoretischen Grundlagen der eingesetzten Verfahren dokumentiert [GITHUB_RESEARCH.md](GITHUB_RESEARCH.md).

## Lokal öffnen (Desktop, Browser & PWA)

- **Windows-Desktop**: `Spreadwerk.cmd` startet den Dienst und das WebView2-Fenster unter `http://127.0.0.1:8766` (Port `8765` bleibt bewusst frei).
- **Browser & WebApp (PWA)**: `Spreadwerk.cmd --browser` oder `python app.py --open` öffnet das Dashboard im Browser. Über `/manifest.webmanifest` lässt es sich als eigenständige Desktop- oder Android-WebApp installieren.
- **Getrennte Vorschau**: `Spreadwerk.cmd --port 8767 --data-dir data/preview` trennt Testdaten vom Hauptkonto.
- **ML-Umgebung**: Bei einer Neuinstallation zuerst `Spreadwerk-ML.cmd` ausführen (Python 3.12 + CPU-PyTorch in `.venv-ml`).

## Einklick-Training, DI-Filter & Trainings-Register

**Training starten** in der Übersicht plant standardmäßig einen `full_history`-Lauf ein. Er wartet auf das laufende Archiv und lädt danach pro EUR-Paar die verfügbaren Tageskerzen von Binance, Bitvavo, Bitstamp und Coinbase. LightGBM prüft die längste zusammenhängende Reihe pro Börse und Paar in drei zeitlich getrennten Fenstern. Die Kostenannahmen für diese Studie sind pro Seite 80 Bp. Gebühr und 5 Bp. Slippage, unter Stress 160 Bp. und 20 Bp. Die Rohdaten und Feature-Matrizen dieses Laufs bleiben im Arbeitsspeicher. Der Bericht speichert Quellenabdeckung, ausgelassene Märkte und Fingerabdrücke.

Kraken steuert pro gültigem EUR-Paar die jüngste öffentliche Tageshistorie bei. Kraken dokumentiert ein Fenster von bis zu 720 Einträgen. Anhand des Zeitstempels schließt Spreadwerk offene Kerzen aus. Das mehrteilige Kraken-Vollarchiv bleibt separat. [Kraken OHLC](https://docs.kraken.com/api-reference/market-data/get-ohlc-data)

Die Live-Schattenschicht sammelt getrennte Sekundenmerkmale für BTC, ETH und SOL aus Binance. Historische Tagesmodelle und Live-Sekundenmodelle sind getrennt. FinBERT verarbeitet öffentliche Feeds von CoinDesk, Cointelegraph und der Federal Reserve mit den vorhandenen lokalen Modellgewichten. Ein Score kann frühestens nach seiner tatsächlichen lokalen Bewertung als Merkmal dienen. Historische Nachrichten vor diesem Zeitpunkt bleiben ohne Score. Fine-Tuning benötigt weiterhin einen eigenen beschrifteten Korpus. [FinBERT](https://huggingface.co/ProsusAI/finbert)

Im Abschnitt **KI-Modelllabor · Einklick-Training & Strategieprüfung** (`#strategy`) stehen drei Trainingsumfänge bereit:

| Auswahl (`#strategy-scope`) | Umfang | Modelle im Lauf |
| --- | --- | --- |
| `all_markets` (Standard) | Alle entdeckten EUR-Spotpaare über Binance, Kraken, Coinbase, Bitstamp und Bitvavo + Echtzeit-Kontext | LightGBM (alle Märkte), PyTorch LSTM, FinRL / PPO |
| `core` | Kernmärkte (BTC, ETH, SOL, XRP, LINK) + Echtzeit-Kontext | LightGBM (Kernmärkte), PyTorch LSTM, FinRL / PPO |
| `orderbook` | Alle Märkte + öffentliches Tardis-1m-Orderbucharchiv (`BTCEUR`) | LightGBM, PyTorch LSTM, FinRL / PPO, Tardis 1m |

Während des Laufs zeigt `#strategy-progress` Phase, Prozentwert und aktuellen Markt. Nach Abschluss dokumentiert `#strategy-cleanup` die verifizierte Bereinigung (`ArchiveStaging`): Jedes temporäre Roharchiv und jeder Zwischenpuffer wird nach Verarbeitung sofort gelöscht (`remaining: 0`, `verified: true`), und veraltete Modellartefakte (`*.lightgbm.txt`, `*.lstm.pt`, `*.ppo.zip`) werden per Garbage Collection (`artifact_gc_deleted`) entfernt.

Zusätzlich schreibt `append_training_ledger()` jeden Lauf als kompakte JSON-Zeile in `data/models/training_ledger.jsonl` (angezeigt im **Verifizierten Trainings-Register** `#strategy-ledger-panel`):
- Zeitpunkt (`started_at`, `finished_at`, `duration_s`) und Umfang (`scope`),
- Historischer Datenzeitraum (`data_from → data_until`) sowie Echtzeit-Fenster & Quote-Anzahl (`realtime_from`, `realtime_until`, `realtime_quotes_count`),
- Abgedeckte Börsen (`venues_covered`), Märkte (`markets_count` + `bars_sha256`), trainierte Modelle (`models_trained`),
- Blockierte Ausreißersignale durch den FreqAI-Dissimilarity-Index (`di_blocked_signals`),
- Verifizierte Rohdaten-Löschung (`deleted`, `recovered`, `remaining == 0`, `verified == True`, `artifact_gc_deleted`).

## Die fünf KI-Architekturen

### 1. LightGBM (Tabellarisch, Multi-Markt-Walk-Forward & FreqAI DI-Filter)

`strategy_lab.py`, `model_data.py` und `model_features.py` laden chronologische EUR-Tageskerzen über öffentliche APIs (Binance, Kraken, Coinbase, Bitstamp, Bitvavo), berechnen 20 kausale Merkmale (`FEATURES[0:12]` plus `trend_20_60`, `close_vs_ema50`, `donchian_pos_20`, `donchian_pos_60`, `vol_ratio`, `ret_60`, `sharpe_20`, `drawdown_60`) und ergänzen kausale Echtzeit-Kennzahlen (`spread_bps`, `imbalance`) aus laufenden Live-Quotes ohne Zukunftsdaten. Jeder Markt wird mit regularisiertem LightGBM (`lambda_l2=2.0`, `feature_fraction=0.8`, `bagging_fraction=0.8`, balancierte Klassengewichte) und einer ausschließlich auf einem inneren gepurgten Trainings-Validierungsschnitt kalibrierten Eintritts-/Austritts-Hysterese (`select_hysteresis` / `apply_hysteresis`) auf drei gepurgten chronologisch getrennten Prüffenstern gegen **EUR-Cash (25 €)**, **passives Halten**, die **20/80-Trendregel** und **Stresskosten** getestet.

In jedem Prüffenster wird `FeatureGuard(threshold=3.5)` ([model_features.py](../model_features.py)) ausschließlich auf den Trainingsmerkmalen gefittet; Test-Eingaben mit einem z-Distanz-RMS über `3.5` werden bei `BUY` auf `HOLD` herabgestuft (`di_blocked_signals`). Der Simulator begrenzt neue Positionen auf 50 % des Kontowerts, prüft Mindestordergrößen und Rundungen, reagiert auf einen 6-%-Close-Stop ab Einstieg und sperrt neue Käufe nach 12 % beobachtetem Drawdown.

### 2. PyTorch LSTM + scikit-learn (Zeitreihen & Candlesticks)

`model_experiments.py` (`lstm_fit`) trainiert ein kompaktes CPU-LSTM über 12-Balken-Fenster auf Basis eines ausschließlich auf den Trainingsdaten gefitteten `StandardScaler`. Bei `all_models=true` läuft es automatisch mit und schreibt seine Ergebnisse in `experimental-both.json` sowie `crypto_daily.json` (`deep_models`).

### 3. FinRL / PPO (Deep Reinforcement Learning)

`model_experiments.py` (`ppo_fit`) trainiert einen PPO-Agenten (`finrl.agents.stablebaselines3.models.DRLAgent` mit Fallback auf `stable_baselines3.PPO`) direkt im Gymnasium-25-€-Portfolio-Simulator unter denselben Kosten- und Drawdown-Regeln.

```powershell
& .\.venv-ml\Scripts\python.exe strategy_lab.py --scope all_markets --all-models
& .\.venv-ml\Scripts\python.exe model_experiments.py --algorithm both
```

### 4. Orderbuch-Mikrostruktur (Tardis 1m & 1s Echtzeit-Schattenmodell)

- **Historisch (1m)**: `orderbook_lab.py` aggregiert ein öffentliches Tardis-Tagesarchiv (`BTCEUR`, `Binance Spot`) zu lückenlosen Minutenbalken (`spread_bps`, `book_imbalance`, Quote-Anzahl als Aktivitätsmaß) und löscht das komprimierte Roharchiv nachweislich vor dem Training ([Details](ORDERBOOK_LAB.md)).
- **Live (1s-Schattenmodus)**: `model_live.py` beobachtet jede Sekunde aktuelle Orderbücher im Arbeitsspeicher (inkl. `multi_venue_quotes`-Zähler), bildet Labels erst nach 12 Sekunden (`HORIZON = 12`), schützt Live-Signale mit `FeatureGuard` (`di_blocked`) und trainiert ab 180 gültigen Beispielen in kleinen Chargen. Die Ausgaben bleiben reine Forschungssignale im Schattenmodus.

### 5. FinBERT (`ProsusAI/finbert` · 440 MB CPU)

`sentiment_worker.py` bewertet englische Finanzschlagzeilen lokal auf der CPU. Das Live-Modell gewichtet verfügbare Scores mit einer Stunde Halbwertszeit. Eigene Archive mit `text`, `published_at`, `available_at` und optional `label` (`positive`, `neutral`, `negative`) lassen sich zeitlich getrennt nachjustieren:

```powershell
& .\.venv-ml\Scripts\python.exe sentiment_worker.py --input C:\Daten\news.jsonl --output data\news_scores.jsonl
& .\.venv-ml\Scripts\python.exe sentiment_worker.py --fine-tune --input C:\Daten\news_labeled.jsonl --output data\finbert-local
```

### Weitere Datenformate (CSV / Aktien / ETFs)

```powershell
& .\.venv-ml\Scripts\python.exe strategy_lab.py --profile equity_swing --csv C:\Daten\etf.csv --rules C:\Daten\limits.json
```

Importdaten erwarten chronologische EUR-Balken (`start,end,open,high,low,close,volume`, optional `spread_bps,imbalance`) als ISO-8601-Zeitstempel mit Zeitzone sowie eine Limitdatei mit `step`, `min_base` und `min_quote`.

## Mikro-Kapital-Allokator & 5-Gate-Schutzschleuse (`#capital`)

- **Allokator (`allocator.py`)**: `compute_allocation()` filtert frische EUR-Märkte auf `min_quote <= deployable_eur`, bewertet Spread (`spread_bps`), Orderbuchtiefe, Hummingbot-Bestands-Skew (`current_balances`) sowie ML-Walk-Forward-Freigabe (`qualified == True`) und teilt das Budget unter Beachtung von `max_coin_share` und `reserve_share` centgenau zu.
- **5-Gate-Schutzschleuse (`live_gate.py`)**: Prüft `min_training_runs` (`>= 3` verifizierte Läufe), `walk_forward_qualified`, `forward_paper_cycles` (`>= 5` positive Umläufe + Vorteil > 0), `drawdown_within_limit` (`< 5,0 %`) und `manual_unlock_and_limits` (Bestätigung `"ECHTGELD-FREIGABE"`, Kill-Switch nicht ausgelöst). Bei fehlenden Paper-Gates oder abweichender Bestätigung antwortet `POST /api/live-gate` mit HTTP `409`; der Ausführungsmodus bleibt dauerhaft `PAPER_ONLY`.

## Lokale Schnittstellen (Dashboard, OpenAI & Anthropic)

Alle Endpunkte laufen lokal auf `127.0.0.1` (Standardport `8766`, Port `8765` bleibt frei) im Modus `PAPER_ONLY`. Für Dashboard-POSTs unter `/api/*` ist `X-Bot-Request: 1` nötig; die Agenten-Endpunkte `/v1/chat/completions` und `/v1/messages` funktionieren direkt mit Standard-OpenAI-/Anthropic-Clients ohne zusätzlichen Custom-Header (mit Host- und Origin-Schutz auf Loopback).

| Methode und Pfad | Payload / Format | Wirkung |
| --- | --- | --- |
| `GET /api/state` | – | Live-Kurse, Paper-Konto, Prüfkonto, Allokation, Live-Gate und kompletter Modellstatus |
| `POST /api/strategy` | `{}` oder `{"scope": "all_markets"\|"core"\|"orderbook", "all_models": true}` | Einklick-Training aller KI-Modelle starten |
| `POST /api/strategy/coach` | `{}` | KI-Trainer-Auswertung (`model_advisor.training_review`) manuell anfordern |
| `POST /api/sentiment` | `{"text": "English financial headline"}` | FinBERT-CPU-Analyse starten |
| `POST /api/qualification` | `{"running": true}` oder `false` | Separates BTC/EUR-Prüfkonto starten oder pausieren |
| `POST /api/run` | `{"running": true}` oder `false` | Haupt-Paper-Arbitrage starten oder pausieren |
| `POST /api/allocation` | `{"budget_eur": 25, "max_coin_share": 0.4, "reserve_share": 0.2, "max_daily_loss_eur": 5}` | Kapital- & Risikolimits aktualisieren und Aufteilung berechnen |
| `POST /api/live-gate` | `{"armed": false}` oder `{"armed": true, "confirm": "ECHTGELD-FREIGABE"}` | Kill-Switch setzen oder 5-Gate-Freigabe prüfen |
| `POST /api/providers/role` | `{"role": "fast_decision"\|"trainer"\|"analyst", "id": "<id>"\|null}` | KI-Anbieterrolle zuweisen oder entfernen |
| `GET /v1/models` | OpenAI-Modellliste | Listet `spreadwerk-operator`, `spreadwerk-ml-lab`, `spreadwerk-arbitrage` |
| `POST /v1/chat/completions` | OpenAI Chat Completions JSON | Lokaler Statusbericht oder explizite Paper-/Trainingssteuerung |
| `POST /v1/messages` | Anthropic Messages JSON | Lokaler Statusbericht oder explizite Paper-/Trainingssteuerung |

Für OpenClaw, Codex, Claude Code, Claude Desktop und Freebuff siehe [OPENCLAW.md](OPENCLAW.md).
