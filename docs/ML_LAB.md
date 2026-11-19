# Modelllabor und Paper-Prüfung

Spreadwerk hat eine schnelle Kurs-Pipeline für Spielgeld und getrennte CPU-Prozesse für LightGBM und FinBERT. Ein lokales Sprachmodell kann die Ergebnisse erklären und über MCP eine Modellprüfung starten. Die Börsenanbindungen verwenden öffentliche Daten.

## Auf diesem Laptop öffnen

- [Aktuelle Browservorschau](http://127.0.0.1:8766/#strategy) mit eigenem Datenordner `data/preview`.
- Windows-Fenster mit derselben Vorschau öffnen über `Spreadwerk.cmd --port 8766 --data-dir data/preview`.
- Das Hauptkonto bleibt im ursprünglichen Datenordner. Nach dem regulären Schließen des bisherigen Spreadwerk-Dienstes öffnet `Spreadwerk.cmd` wieder die Standardinstanz auf Port 8765.
- Bei einer Neuinstallation zuerst `Spreadwerk-ML.cmd` ausführen. Der Starter verwendet Python 3.12 und CPU-PyTorch.

## LightGBM

Die Schaltfläche **Modell prüfen** trainiert die Tagesvariante anhand abgeschlossener öffentlicher BTC/EUR- und ETH/EUR-Kerzen von Binance. Der Bericht enthält drei chronologisch nachgelagerte Prüffenster. Labels, die über den Trainingsschluss hinausreichen, werden aus dem Training entfernt. Features werden am Balkenende gebildet und die simulierte Ausführung folgt an der nächsten Eröffnung. Das Modell liefert BUY, SELL oder HOLD. Geprüft werden EUR-Cash, passives Halten mit gleicher Startgröße, die feste 20/80-Trendregel und doppelte Modellkosten. [Binance Marktdaten](https://developers.binance.com/en/docs/products/spot/rest-api/market-data-endpoints)

Der Simulator begrenzt neue Positionen auf 50 % des Kontowerts, prüft Mindestgröße und Rundung und modelliert Gebühren sowie schlechtere Ausführung. Er reagiert auf einen Schlusskursverlust von 6 % ab Einstieg und stoppt neue Käufe nach einem beobachteten Drawdown von 12 %. Ein Stop signalisiert die Ausführung zum nächsten Balken. Die tatsächlich modellierte Verlusthöhe kann bei Kurssprüngen größer sein.

Das separate Sekundenprofil beobachtet frische Binance-BTC-Orderbücher, modelliert Spread und Größenungleichgewicht und bildet Labels erst nach zwölf weiteren Sekunden. Fehlende Abschnitte werden ausgelassen. Das Volumenfeld ist dort ein Orderbuchgrößen-Proxy. Der Prozess trainiert im laufenden Betrieb in kleinen Chargen, misst eine nachgelagerte Testgruppe und gibt Schattenentscheidungen aus. Er hält die Eingabereihen im Arbeitsspeicher. Jede abgeschlossene Charge hinterlässt nur den angepassten Modellzustand und Kennzahlen im Prozess. Der Tageslauf speichert LightGBM-Textmodelle und einen JSON-Bericht. Der Bot überträgt Forschungsmodelle nicht automatisch ins Orderjournal.

### Weitere Datenformate

```powershell
& .\.venv-ml\Scripts\python.exe strategy_lab.py --profile equity_swing --csv C:\Daten\etf.csv --rules C:\Daten\limits.json
```

Importdaten sind chronologisch sortierte EUR-Balken mit den Spalten `start,end,open,high,low,close,volume`. Zeiten sind ISO 8601 mit Zeitzone. Optionale Spalten sind `spread_bps,imbalance`. Die Limitdatei enthält Dezimalstrings für `step,min_base,min_quote`. Für Sekundenimporte `--profile crypto_scalp` wählen. Der Aktien-/ETF-Pfad ist ein Importadapter für Stunden- oder Tagesdaten. Eine Verbindung zu einem Aktienbroker ist für spätere Arbeit vorgesehen.

## FinBERT

Im Modelllabor eine englische Finanzmeldung eingeben und **Sentiment prüfen** wählen. `ProsusAI/finbert` läuft in einem eigenen CPU-Prozess. Die Oberfläche zeigt Score und Konfidenz. Das Live-Modell verwendet verfügbare Scores mit einer Stunde Halbwertszeit für BTC/EUR; daher nur relevante BTC-Meldungen eingeben. Im Tages-Backtest bleiben die Sentimentfelder ohne zeitgestempeltes Archiv leer. [FinBERT-Modell und Forschungs-Lizenz](https://huggingface.co/ProsusAI/finbert)

Für einen eigenen Korpus wird pro Zeile ein JSON-Objekt mit `text`, `published_at` und dem Zeitpunkt `available_at` benötigt, zu dem die Meldung tatsächlich vorlag. Für Fine-Tuning zusätzlich `label` mit `positive`, `neutral` oder `negative` angeben. Der CPU-Lauf passt den letzten Encoderblock und den Klassifikationskopf an und prüft spätere Nachrichten gesondert.

```powershell
& .\.venv-ml\Scripts\python.exe sentiment_worker.py --input C:\Daten\news.jsonl --output data\news_scores.jsonl
& .\.venv-ml\Scripts\python.exe sentiment_worker.py --fine-tune --input C:\Daten\news_labeled.jsonl --output data\finbert-local
```

Scores können mit `strategy_lab.py --csv ... --rules ... --sentiment data/news_scores.jsonl` zeitlich verknüpft werden. Die Feldzuordnung muss den Markt betreffen. Eigene Ursprungsdateien bleiben erhalten. Kursgewinne und Verluste ersetzen keine Finanztextlabels.

## LSTM und PPO

```powershell
& .\.venv-ml\Scripts\python.exe model_experiments.py --algorithm both
```

Das kleine CPU-LSTM verwendet PyTorch und einen auf der Trainingsmenge gefitteten scikit-learn-Scaler. PPO verwendet dieselben Portfolio-Regeln im Gymnasium-Simulator. Ist FinRL mit seinen optionalen Abhängigkeiten importierbar, wird dessen `DRLAgent` verwendet. Mit `--strict-finrl` verlangt der Lauf FinRL ausdrücklich. Die Modelle vergleichen sich auf dem letzten BTC/EUR-Prüffenster und bleiben Forschungsartefakte.

## Lokale Schnittstellen

OpenAI Chat Completions, Gemini über den OpenAI-kompatiblen Adapter und Anthropic Messages lassen sich unter **KI-Anbieter** konfigurieren. Windows schützt gespeicherte Schlüssel. Diese Anbieter sind für Analyse zuständig. LightGBM braucht keinen Cloud-Schlüssel. [Anthropic API](https://platform.claude.com/docs/en/api/overview) · [Gemini OpenAI-Kompatibilität](https://ai.google.dev/gemini-api/docs/openai)

Clients erreichen die direkte Paper-API nur lokal. Für Schreibanfragen sind JSON und der Header `X-Bot-Request: 1` erforderlich.

| Methode und Pfad | JSON für POST | Wirkung |
| --- | --- | --- |
| `GET /api/state` | – | Kurse, Paper-Status, Forschungs- und Modellstatus |
| `POST /api/strategy` | `{}` | Öffentliche LightGBM-Tagesprüfung starten |
| `POST /api/sentiment` | `{"text":"English financial headline"}` | FinBERT CPU-Analyse starten |
| `POST /api/qualification` | `{"running":true}` oder `false` | Separates Paper-Prüfkonto starten oder pausieren |
| `POST /api/run` | `{"running":true}` oder `false` | Haupt-Paper-Simulation starten oder pausieren |

Für Codex, OpenClaw und Claude siehe [MCP-Einrichtung](OPENCLAW.md). Der Standardzugriff liest kompakte Prüfwerte. Schreibzugriff für eine neue Modellprüfung wird ausdrücklich beim MCP-Start freigegeben.
