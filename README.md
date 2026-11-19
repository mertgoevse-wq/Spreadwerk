# Spreadwerk

Spreadwerk ist eine lokale Spielgeld-, Paper-Arbitrage-, Mikro-Kapital- und CPU-Modelllabor-Anwendung auf Branch `main`. Das Dashboard ermittelt native EUR-Spotmärkte auf **Kraken**, **Coinbase**, **Bitstamp**, **Bitvavo** und **Binance** mit öffentlichen Marktdaten, verwaltet Multi-Provider-KI-Rollen (Live-Entscheider, KI-Trainer, Analyst), prüft fünf ML-Architekturen im Walk-Forward-Verfahren und schützt den Übergang über ein verifiziertes Trainings-Register sowie eine 5-Gate-Schutzschleuse (`PAPER_ONLY`).

## Start

1. **Windows-Desktop**: Doppelklicke auf `Spreadwerk.cmd` (öffnet WebView2-Fenster und lokalen Dienst unter `http://127.0.0.1:8766`; Port `8765` bleibt bewusst frei).
2. **Browser / WebApp (PWA)**: Starte `./Spreadwerk.cmd --browser` oder `python app.py --open`. Über `/manifest.webmanifest` lässt sich das Dashboard als eigenständige Desktop- oder Android-WebApp installieren.
3. **ML-Umgebung**: Für LightGBM, PyTorch LSTM, FinRL/PPO und FinBERT einmalig `Spreadwerk-ML.cmd` ausführen (Python 3.12 CPU in `.venv-ml`).
4. **Getrennte Vorschau**: `Spreadwerk.cmd --port 8767 --data-dir data/preview` nutzt einen eigenen Datenordner, ohne die Hauptinstanz zu stören.

**Strategie-Schwarm** im KI-Labor startet einen lokalen Paper-Backtest mit bis zu 300.000 Konfigurationen im Standardlauf. Datenquellen, Fortschritt, Gebühren und Abschlusstests sind im [Schwarm-Labor](docs/SWARM_LAB.md) dokumentiert.

## Paper-Arbitrage (25 €) & Live-Prüfkonto

- **Hauptkonto (`data/paper.db`)**: Startet mit je 12,50 € auf Kraken und Coinbase, baut auf Coinbase einmalig einen virtuellen Startbestand auf und prüft nach zwei frischen Kursbestätigungen auf Netto-Spreads nach Gebühren (`0,80 %` Kraken, `0,60 %` Coinbase, `0,05 %` Slippage und Nettopuffer). Zusätzlich werden `max_drawdown_pct`, `max_drawdown_eur` und `blocked_by_cost_count` ausgewiesen.
- **Separates Live-Prüfkonto (`data/qualification-v1.db`)**: Prüft BTC/EUR zwischen Binance und Bitvavo mit eigenen 25 € Spielgeld, berücksichtigt vollständige Hin- und Rückumläufe (`cycle_hurdle_bps = 65` Bp., `max_drawdown_eur`) und vergleicht laufend gegen passives Halten desselben Startbestands.
- **Sicherheit**: Spreadwerk nutzt ausschließlich öffentliche Marktdaten und enthält keine Schnittstelle für Echtgeldorders (`mode = "PAPER_ONLY"`).

## Historische Kalibrierung, KI-Modelllabor & Trainings-Register

Unter **KI-Modelllabor · Einklick-Training & Strategieprüfung** (`#strategy`) trainiert **Alle KI-Modelle trainieren (Historie + Echtzeit)** im gewählten Umfang (`all_markets`, `core`, `orderbook`) fünf CPU-Architekturen gemeinsam:

1. **LightGBM**: Multi-Markt-Walk-Forward über entdeckte EUR-Paare auf Binance, Kraken, Coinbase, Bitstamp und Bitvavo (3 gepurgte chronologische Prüffenster, Basis- & Stresskosten vs. EUR-Cash 25 €, Passiv und 20/80-Trend, inkl. Echtzeit-Kontext und FreqAI-Dissimilarity-Index `FeatureGuard`).
2. **PyTorch LSTM + scikit-learn**: 12-Balken-Zeitreihenmodell mit trainingsseitigem `StandardScaler`.
3. **FinRL / PPO**: Deep-Reinforcement-Learning-Agent (`DRLAgent` / Stable-Baselines3) im 25-€-Gymnasium-Simulator.
4. **Orderbuch-Mikrostruktur**: Optionales Tardis-1m-Orderbucharchiv (`orderbook_lab.py`) und kontinuierliches 1s-Echtzeit-Schattenmodell (`model_live.py` inkl. `FeatureGuard` `di_blocked`).
5. **FinBERT**: Lokale CPU-Analyse englischer Finanzschlagzeilen mit `ProsusAI/finbert` inkl. zeitgestempeltem Fine-Tuning (`sentiment_worker.py`).

- **Verifiziertes Trainings-Register (`training_ledger.jsonl`)**: Jeder abgeschlossene Lauf wird mit historischem Zeitraum (`data_from → data_until`), Echtzeit-Fenster (`realtime_quotes_count`), Märkten, Modellen, DI-Ausreißerblockaden (`di_blocked_signals`) und bestätigter Rohdaten-Löschung (`ArchiveStaging`, `remaining == 0`, `verified == True`, `artifact_gc_deleted`) protokolliert.
- **KI-Trainer-Auswertung (`#strategy-coach`)**: Nach jedem Lauf (oder manuell via `POST /api/strategy/coach`) bewertet die Rolle `trainer` den kompakten Laufbericht (`KEEP_PAPER`, `TUNE_FEATURES`, `LOWER_RISK`) über `model_advisor.training_review()`.
- Details zu den Open-Source-Grundlagen stehen in [docs/GITHUB_RESEARCH.md](docs/GITHUB_RESEARCH.md), [docs/ML_LAB.md](docs/ML_LAB.md) und [docs/ORDERBOOK_LAB.md](docs/ORDERBOOK_LAB.md).

## Mikro-Kapital-Allokator & 5-Gate-Schutzschleuse (`#capital`)

- **Mikro-Kapital-Allokator (`allocator.py`, `POST /api/allocation`)**: Verteilt das konfigurierbare Startbudget (Standard `25 €`, Reserve `20 %`, Max. Coin-Anteil `40 %`, Max. Tagesverlust `5 €`) nach Mindestordergröße (`min_quote`), Spread, Orderbuchtiefe, Hummingbot-Inventory-Skew und ML-Walk-Forward-Freigabe.
- **5-Gate Echtgeld-Schutzschleuse (`live_gate.py`, `POST /api/live-gate`)**: Prüft objektiv `>= 3` verifizierte Trainingsläufe, bestandene Walk-Forward-Qualifikation, `>= 5` positive Umläufe im Prüfkonto, Drawdown `< 5,0 %` sowie manuelle Bestätigung (`"ECHTGELD-FREIGABE"`) inkl. Not-Aus-Kill-Switch. Das System bleibt unabhängig davon dauerhaft auf `mode == "PAPER_ONLY"`.

## KI-Anbieter, Rollenverteilung, OpenClaw & Agenten-API

Unter **KI-Anbieter** (`#providers`) lassen sich Schlüssel im Klartext eingeben, mit **Nur speichern (Schlüssel sichern)** (`activate=false`) auch ohne vorab gewähltes Modell per Windows-DPAPI verschlüsseln und drei spezialisierten Rollen (`POST /api/providers/role`) zuweisen:

- **Schnelle Live-Entscheidung (`fast_decision`)**: z. B. Ollama (`qwen3:4b-instruct-2507-q4_K_M`), OpenClaw Gateway, Bionic oder LM Studio.
- **KI-Training & Coach (`trainer`)**: z. B. **OpenRouter** (`https://openrouter.ai/api/v1`, `:free`-Tagging, `openrouter/free`), **FreeLLMAPI** (`http://localhost:3001/v1`, editierbare URL, `auto`), NVIDIA NIM, Groq, Kilo AI Gateway, OmniRoute, OpenAI, Gemini oder Anthropic.
- **Markt-/News-Analyst (`analyst`)**: Ergänzende Auswertung & Fallback für Coach-Analysen.

### MCP & Loopback-API für Agenten

- **MCP (OpenClaw, Freebuff, Codex, Claude)**: Bereitgestellt durch `openclaw_mcp.py` und vorkonfiguriert in [`.agents/mcp.json`](.agents/mcp.json). Zusätzlich serviert das Dashboard denselben Werkzeugkatalog als **Streamable HTTP** unter `POST http://127.0.0.1:8766/mcp`; OpenClaw wird global über `openclaw config set mcp.servers.spreadwerk …` angebunden. Einrichtung siehe [docs/OPENCLAW.md](docs/OPENCLAW.md).
- **OpenClaw-Rollen (`openclaw_bridge.py`)**: Spreadwerk startet mit dem Dienst eine lokale OpenAI-kompatible Brücke auf `http://127.0.0.1:18790/v1`. Die Modelle `openclaw/fast`, `openclaw/trainer` und `openclaw/analyst` führen je einen `openclaw infer model run --local`-Aufruf aus und sind den Rollen `fast_decision`, `trainer` und `analyst` zugewiesen; Modell/Agent stehen in `[openclaw]` der `config.local.toml`. Damit bewertet OpenClaw Trainingsläufe (`POST /api/strategy/coach`) und Live-Entscheidungen, ohne dass Gateway-Token in Spreadwerk liegen.
- **OpenAI- & Anthropic-kompatible Endpunkte (Port `8766`, Loopback `127.0.0.1`)**:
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
