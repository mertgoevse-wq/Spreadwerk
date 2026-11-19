# Spreadwerk

Spreadwerk ist eine lokale Spielgeld-, Paper-Arbitrage- und CPU-Modelllabor-Anwendung auf Branch `main`. Das Dashboard ermittelt native EUR-Spotmärkte auf **Kraken**, **Coinbase**, **Bitstamp**, **Bitvavo** und **Binance** mit öffentlichen Marktdaten, startet mit 25 € virtuellem Guthaben und bietet Desktop-Fenster (WebView2), Browser-Ansicht, installierbare PWA (`/manifest.webmanifest`) sowie lokale MCP- und OpenAI-/Anthropic-Endpunkte.

## Start

1. **Windows-Desktop**: Doppelklicke auf `Spreadwerk.cmd` (öffnet WebView2-Fenster und lokalen Dienst unter `http://127.0.0.1:8766`; Port `8765` bleibt bewusst frei).
2. **Browser / WebApp (PWA)**: Starte `./Spreadwerk.cmd --browser` oder `python app.py --open`. Über `/manifest.webmanifest` lässt sich das Dashboard auch als eigenständige Desktop- oder Android-WebApp installieren.
3. **ML-Umgebung**: Für LightGBM, PyTorch LSTM, FinRL/PPO und FinBERT einmalig `Spreadwerk-ML.cmd` ausführen (Python 3.12 CPU in `.venv-ml`).
4. **Getrennte Vorschau**: `Spreadwerk.cmd --port 8767 --data-dir data/preview` nutzt einen eigenen Datenordner, ohne die Hauptinstanz zu stören.

## Paper-Arbitrage (25 €) & Live-Prüfkonto

- **Hauptkonto (`data/paper.db`)**: Startet mit je 12,50 € auf Kraken und Coinbase, baut auf Coinbase einmalig einen virtuellen Startbestand auf und prüft nach zwei frischen Kursbestätigungen auf Netto-Spreads nach Gebühren (`0,80 %` Kraken, `0,60 %` Coinbase, `0,05 %` Slippage und Nettopuffer). Zusätzlich werden `max_drawdown_pct`, `max_drawdown_eur` und `blocked_by_cost_count` ausgewiesen.
- **Separates Live-Prüfkonto (`data/qualification-v1.db`)**: Prüft BTC/EUR zwischen Binance und Bitvavo mit eigenen 25 € Spielgeld, berücksichtigt vollständige Hin- und Rückumläufe (`cycle_hurdle_bps = 65` Bp., `max_drawdown_eur`) und vergleicht laufend gegen passives Halten desselben Startbestands.
- **Sicherheit**: Spreadwerk nutzt ausschließlich öffentliche Marktdaten und enthält keine Schnittstelle für Echtgeldorders (`mode = "PAPER_ONLY"`).

## Historische Kalibrierung & KI-Modelllabor (Einklick-Training)

Unter **KI-Modelllabor · Einklick-Training & Strategieprüfung** (`#strategy`) trainiert **Alle KI-Modelle trainieren (Historie + Echtzeit)** im gewählten Umfang (`all_markets`, `core`, `orderbook`) fünf CPU-Architekturen gemeinsam:

1. **LightGBM**: Multi-Markt-Walk-Forward über entdeckte EUR-Paare auf Binance, Kraken, Coinbase, Bitstamp und Bitvavo (3 chronologische Prüffenster, Basis- & Stresskosten vs. EUR-Cash 25 €, Passiv und 20/80-Trend, inkl. Echtzeit-Kontext).
2. **PyTorch LSTM + scikit-learn**: 12-Balken-Zeitreihenmodell mit trainingsseitigem `StandardScaler`.
3. **FinRL / PPO**: Deep-Reinforcement-Learning-Agent (`DRLAgent` / Stable-Baselines3) im 25-€-Gymnasium-Simulator.
4. **Orderbuch-Mikrostruktur**: Optionales Tardis-1m-Orderbucharchiv (`orderbook_lab.py`) und kontinuierliches 1s-Echtzeit-Schattenmodell (`model_live.py`).
5. **FinBERT**: Lokale CPU-Analyse englischer Finanzschlagzeilen mit `ProsusAI/finbert` inkl. zeitgestempeltem Fine-Tuning (`sentiment_worker.py`).

**Verifizierte Rohdaten-Bereinigung**: Heruntergeladene Archive und temporäre Feature-Puffer werden über `ArchiveStaging` (`data/.research-staging`) unmittelbar nach Verarbeitung gelöscht, mit protokollierter Prüfung (`created`, `deleted`, `remaining == 0`, `verified == True`) sowie automatischer Garbage Collection veralteter Modellartefakte (`artifact_gc_deleted`). Details stehen in [docs/ML_LAB.md](docs/ML_LAB.md) und [docs/ORDERBOOK_LAB.md](docs/ORDERBOOK_LAB.md).

## KI-Anbieter, OpenClaw & lokale Agenten-API

Unter **KI-Anbieter** lassen sich lokale und externe Modelle verwalten (Schlüssel unter Windows per DPAPI geschützt):

| Anbieter / Preset | Einrichtung |
| --- | --- |
| OpenClaw Gateway (Lokal) | `http://localhost:18789/v1` · Vorgeschlagen: `qwen3:4b-instruct-2507-q4_K_M` |
| Ollama | `http://localhost:11434/v1` · Empfohlen für **Intel Core i5-1240U / 16 GB RAM / Iris Xe**: `qwen3:4b-instruct-2507-q4_K_M` (~3,19 GB RAM, `thinking: false`) |
| Groq / NVIDIA NIM / BluesMinds | API-Schlüssel eintragen und **Modelle abrufen** |
| Kilo AI Gateway / OmniRoute | `kilo-auto/free` oder lokales Gateway unter `http://localhost:20128/v1` |
| Bionic / LM Studio / OpenAI / Gemini / Anthropic | Standard-OpenAI- oder Anthropic-API-Format bzw. lokale `/v1`-Adresse |

### MCP & Loopback-API für Agenten

- **MCP (OpenClaw, Freebuff, Codex, Claude)**: Bereitgestellt durch `openclaw_mcp.py` und vorkonfiguriert in [`.agents/mcp.json`](.agents/mcp.json). Einrichtung siehe [docs/OPENCLAW.md](docs/OPENCLAW.md).
- **OpenAI- & Anthropic-kompatible Endpunkte (derselbe Port, Loopback `127.0.0.1`)**:
  - `GET /v1/models` (`spreadwerk-operator`, `spreadwerk-ml-lab`, `spreadwerk-arbitrage`)
  - `POST /v1/chat/completions` (OpenAI-kompatibel)
  - `POST /v1/messages` (Anthropic-kompatibel)

## Verifikation

```powershell
python -m unittest discover -s tests -v
node --check static/app.js
node --check static/workbench.js
```

Weitere Hinweise zur Übergabe stehen in [docs/AGENT_HANDOFF.md](docs/AGENT_HANDOFF.md).
