# Übergabe an Antigravity, Gemini und Freebuff

Stand 19. November 2026. Projektordner `C:\Users\Win11 Pro\Documents\ChatGPT\Tradingbot`. Die vorherige [Freebuff-Übergabe](../FREEBUFF_HANDOFF.md) erklärt das bestehende Binance/Bitvavo-Prüfkonto. Antigravity und Freebuff können diesen Ordner direkt öffnen. Die [MCP-Anleitung](OPENCLAW.md) hilft bei der Anbindung, die [API- und Modellanleitung](ML_LAB.md) bei der Bedienung.

## Aktueller Betrieb

- Aktuelle Browservorschau auf [Port 8766](http://127.0.0.1:8766/#strategy), Datenordner `data/preview`. Windows-Fenster öffnen mit `Spreadwerk.cmd --port 8766 --data-dir data/preview`.
- Die bisherige Instanz auf 8765 verwendet ihren bisherigen Datenordner. Sie wurde beim Bereitstellen der neuen Vorschau nicht beendet. Für die Standardinstanz die laufenden Jobs prüfen, regulär schließen und dann mit `Spreadwerk.cmd` neu starten.
- `Spreadwerk-ML.cmd` richtet bei Bedarf die zusätzliche Python-3.12-CPU-Umgebung ein. Browser und WebView2-Ansicht haben denselben Stand im Workspace.
- OpenClaw wurde im Projekt isoliert getestet. Das Nutzerprofil wurde nicht verändert. `qwen3:4b-instruct-2507-q4_K_M` lieferte in drei deutschen Toolaufgaben korrekte Ergebnisse. Auf diesem Laptop etwa 17 Sekunden für warme Aufrufe, etwa 3,19 GB Modellbelegung bei Kontext 4.096.

## Training und Befund

- `strategy_lab.py` trainiert LightGBM mit kausalen Features und drei chronologischen Prüffenstern. Basis und Stresskosten werden gegen EUR-Cash, passives Halten und eine 20/80-Trendregel verglichen. BTC/EUR und ETH/EUR mit je 2.148 Binance-Tageskerzen wurden geprüft. Beide blieben unter 25 € Startkapital in allen drei Prüffenstern. Kein Kandidat bestanden.
- `orderbook_lab.py` prüft öffentliche Tardis-Binance-Quotes. Nach 267.252 Kursupdates blieben 1.440 lückenlose Minuten und 1.410 Feature-Beispiele. Basis-Endwerte 25,19 €, 25,00 €, 25,00 €. Der erste Teil hatte einen zum Ende markierten Kauf. Es gab keinen vollständigen Umlauf. Das temporäre Archiv wurde gelöscht. [Details](ORDERBOOK_LAB.md)
- `model_live.py` sammelt in einem eigenen Prozess frequente Orderbuchbeobachtungen und bildet Labels verzögert. Das Modell entscheidet im Schattenmodus. `sentiment_worker.py` wertet englische Nachrichten auf der CPU aus und bietet Fine-Tuning für eigene zeitgestempelte Labels. Der öffentliche Tageslauf hat keine historische Newsquelle. `model_experiments.py` vergleicht LSTM und PPO. Der genutzte PPO-Adapter steht im jeweiligen Ergebnis.
- Im Starttest auf 8766 wurden 442 frische Sekundenbeobachtungen und 30 vollständig beschriftete Beispiele gemessen. Die erste Fit-Charge benötigt 180 Beispiele. Eine Testmeldung wurde vom echten FinBERT-Worker als positiv mit 95,96 % Konfidenz eingestuft. Der Kaltlauf dauerte etwa 60 Sekunden.
- Die [Video-Recherche](VIDEO_RESEARCH.md) enthält die veröffentlichte Kandidatenliste, nachweislich gelesene Untertitel und Quellenlücken. Aus ihr übernommen wurden der Vergleich mit Nichtstun und einer festen Regel, die Prüfung nach Kosten, zeitlich getrennte Validierung und Zurückhaltung bei unrealistischen historischen Ausführungen.

## Reproduzierbar weiterarbeiten

1. `python -m unittest discover -s tests -q` und `node --check static/workbench.js`.
2. Auf 8766 den Modellstatus über `GET /api/state` prüfen. Historische Ergebnisse stehen unter `data/preview/models/crypto_daily.json`, der separate historische Orderbuchlauf unter `data/models/crypto_orderbook_1m.json`. Die Live-Modelle und FinBERT-Resultate sind zur Laufzeit sichtbar.
3. Für eine Fortsetzung neue Prüffenster und ein neues Kandidaten-Release verwenden. Vergleiche realistische Auftragstiefe, Gebühren und Rebalancing, bevor ein vorwärts laufender Spielgeldversuch angepasst wird.
4. Für Sentiment einen eigenen, zeitgestempelten Nachrichtensatz zusammenstellen und Labels prüfen. Für Aktien/ETFs gibt es einen CSV-Import mit Handelsgrenzen. Der nächste Integrationsschritt wäre ein zusätzlicher Papierdatenadapter für einen konkreten Broker.
