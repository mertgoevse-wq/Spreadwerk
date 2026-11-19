# Modelllabor und Paper-Prüfung

Spreadwerk kombiniert eine schnelle Kurs-Pipeline für Spielgeld mit einem einheitlichen CPU-Modelllabor für **LightGBM**, **PyTorch LSTM + scikit-learn**, **FinRL / PPO**, **Orderbuch-Mikrostruktur (1m & 1s)** und **FinBERT**. Ein lokales Sprachmodell oder ein externer Agent kann den Status erklären und über MCP oder die lokale `/v1`-API eine Modellprüfung starten. Alle Börsenanbindungen verwenden ausschließlich öffentliche Marktdaten (`PAPER_ONLY`).

## Lokal öffnen (Desktop, Browser & PWA)

- **Windows-Desktop**: `Spreadwerk.cmd` startet den Dienst und das WebView2-Fenster unter `http://127.0.0.1:8766` (Port `8765` bleibt bewusst frei).
- **Browser & WebApp (PWA)**: `Spreadwerk.cmd --browser` oder `python app.py --open` öffnet das Dashboard im Browser. Über `/manifest.webmanifest` lässt es sich als eigenständige Desktop- oder Android-WebApp installieren.
- **Getrennte Vorschau**: `Spreadwerk.cmd --port 8767 --data-dir data/preview` trennt Testdaten vom Hauptkonto.
- **ML-Umgebung**: Bei einer Neuinstallation zuerst `Spreadwerk-ML.cmd` ausführen (Python 3.12 + CPU-PyTorch in `.venv-ml`).

## Einklick-Training & verifizierte Rohdaten-Löschung

Im Abschnitt **KI-Modelllabor · Einklick-Training & Strategieprüfung** (`#strategy`) stehen drei Trainingsumfänge bereit:

| Auswahl (`#strategy-scope`) | Umfang | Modelle im Lauf |
| --- | --- | --- |
| `all_markets` (Standard) | Alle entdeckten EUR-Spotpaare über Binance, Kraken, Coinbase, Bitstamp und Bitvavo + Echtzeit-Kontext | LightGBM (alle Märkte), PyTorch LSTM, FinRL / PPO |
| `core` | Kernmärkte (BTC, ETH, SOL, XRP, LINK) + Echtzeit-Kontext | LightGBM (Kernmärkte), PyTorch LSTM, FinRL / PPO |
| `orderbook` | Alle Märkte + öffentliches Tardis-1m-Orderbucharchiv (`BTCEUR`) | LightGBM, PyTorch LSTM, FinRL / PPO, Tardis 1m |

Während des Laufs zeigt `#strategy-progress` Phase, Prozentwert und aktuellen Markt. Nach Abschluss dokumentiert `#strategy-cleanup` die verifizierte Bereinigung (`ArchiveStaging`): Jedes temporäre Roharchiv und jeder Zwischenpuffer wird nach Verarbeitung sofort gelöscht (`remaining: 0`, `verified: true`), und veraltete Modellartefakte (`*.lightgbm.txt`, `*.lstm.pt`, `*.ppo.zip`) werden per Garbage Collection (`artifact_gc_deleted`) entfernt.

## Die fünf KI-Architekturen

### 1. LightGBM (Tabellarisch & Multi-Markt-Walk-Forward)

`strategy_lab.py` und `model_data.py` laden chronologische EUR-Tageskerzen über öffentliche APIs (Binance, Kraken, Coinbase, Bitstamp, Bitvavo) und ergänzen kausale Echtzeit-Kennzahlen (`spread_bps`, `imbalance`) aus laufenden Live-Quotes ohne Zukunftsdaten. Jeder Markt wird auf drei chronologisch getrennten Prüffenstern gegen **EUR-Cash (25 €)**, **passives Halten**, die **20/80-Trendregel** und **Stresskosten (40 Bp./Seite)** getestet.

Der Simulator begrenzt neue Positionen auf 50 % des Kontowerts, prüft Mindestordergrößen und Rundungen, reagiert auf einen 6-%-Close-Stop ab Einstieg und sperrt neue Käufe nach 12 % beobachtetem Drawdown.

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
- **Live (1s-Schattenmodus)**: `model_live.py` beobachtet jede Sekunde aktuelle Orderbücher im Arbeitsspeicher (inkl. `multi_venue_quotes`-Zähler), bildet Labels erst nach 12 Sekunden (`HORIZON = 12`) und trainiert ab 180 gültigen Beispielen in kleinen Chargen. Die Ausgaben bleiben reine Forschungssignale im Schattenmodus.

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

## Lokale Schnittstellen (Dashboard, OpenAI & Anthropic)

Alle Endpunkte laufen lokal auf `127.0.0.1` (Standardport `8766`, Port `8765` bleibt frei) im Modus `PAPER_ONLY`. Für Dashboard-POSTs unter `/api/*` ist `X-Bot-Request: 1` nötig; die Agenten-Endpunkte `/v1/chat/completions` und `/v1/messages` funktionieren direkt mit Standard-OpenAI-/Anthropic-Clients ohne zusätzlichen Custom-Header (mit Host- und Origin-Schutz auf Loopback).

| Methode und Pfad | Payload / Format | Wirkung |
| --- | --- | --- |
| `GET /api/state` | – | Live-Kurse, Paper-Konto, Prüfkonto und kompletter Modellstatus |
| `POST /api/strategy` | `{}` oder `{"scope": "all_markets"\|"core"\|"orderbook", "all_models": true}` | Einklick-Training aller KI-Modelle starten |
| `POST /api/sentiment` | `{"text": "English financial headline"}` | FinBERT-CPU-Analyse starten |
| `POST /api/qualification` | `{"running": true}` oder `false` | Separates BTC/EUR-Prüfkonto starten oder pausieren |
| `POST /api/run` | `{"running": true}` oder `false` | Haupt-Paper-Arbitrage starten oder pausieren |
| `GET /v1/models` | OpenAI-Modellliste | Listet `spreadwerk-operator`, `spreadwerk-ml-lab`, `spreadwerk-arbitrage` |
| `POST /v1/chat/completions` | OpenAI Chat Completions JSON | Lokaler Statusbericht oder explizite Paper-/Trainingssteuerung |
| `POST /v1/messages` | Anthropic Messages JSON | Lokaler Statusbericht oder explizite Paper-/Trainingssteuerung |

Für OpenClaw, Codex, Claude und Freebuff siehe [OPENCLAW.md](OPENCLAW.md).
