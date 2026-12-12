# Spreadwerk

Lokaler Papierhandel und Krypto-Forschung für Windows. Spreadwerk zeigt öffentliche Euro-Kurse, prüft Strategien nach Kosten und trainiert Modelle auf der CPU. Die Oberfläche ist in vier Tabs gegliedert — **Übersicht**, **Märkte**, **Training** und **Labor** — und kennt zwei Ansichten: **Aufgeräumt** zeigt nur das eine Spielgeldkonto, den Kurschart und die wichtigsten Schalter; **Profi** blendet News, Weltmärkte, Kontodetails und Systemstatus zusätzlich ein. Alle Analyse-, Anbieter- und Schutzfunktionen bleiben unter **Labor** erhalten.

Ein Knopf startet die **Trainings-Suite**: FinBERT, LightGBM, PyTorch LSTM, FinRL/PPO, Orderbuch-Mikrostruktur, Qwen Lokal und den KI-Trainer nacheinander. Ein Dock im Kopf und eine Modellliste zeigen jederzeit, was gerade trainiert und wie weit der Lauf ist.

| Bereich | Funktion |
| --- | --- |
| Märkte | Öffentliche EUR-Kurse von Binance, Bitstamp, Bitvavo, Coinbase und Kraken |
| Einklick-Training | LightGBM mit öffentlichen Tagesdaten von fünf Börsen, LSTM und PPO auf einer Referenzreihe sowie getrenntes Live-Schattenlernen |
| Trainings-Suite | Ein Knopf für FinBERT, LightGBM, LSTM, PPO, Orderbuch, Qwen und Trainer-Review — mit Live-Fortschritt je Modell und Stopp-Knopf |
| Nachrichten | FinBERT bewertet öffentliche Schlagzeilen lokal; neun Feeds inkl. Reuters, AP, CNBC, MarketWatch, Bloomberg, Binance News, Fed und EZB werden alle 30 s abgefragt und kausal den Kerzen-Zeitpunkten zugeordnet |
| Benchmark | LightGBM, LSTM und PPO gegen Passiv und 20/80-Trend, je Markt und als `benchmark.json` über `/api/benchmark` |
| KI-Anbieter | Schnellauswahl für geprüfte Paper-Routen, Trainer für Ergebnisse, Analyst für manuelle Marktanalysen |
| Strategietest | Bis zu 300.000 Parameterkombinationen, getrennte Prüffenster und Kostenstress für eingefrorene Finalisten |

## Vollautonomer Mikrohandel (Spielgeld)

Ein Schalter startet den autonomen Mikrohandel auf dem bestehenden Spielgeldkonto. Der Motor (`microtrade.py`) handelt kleine Tickets (2 % des Eigenkapitals, 1–25 €), kauft nur bei einem frischen, engen Zwei-Seiten-Kurs nach einem kurzfristigen Kursrückgang und schließt über Take-Profit, Stop, Zeitstopp oder Mean-Reversion. Harte Grenzen begrenzen Tagesverlust (3 %), Drawdown (10 %, Kill-Switch mit Glattstellung), Positionen, Exposure, Einstiege pro Stunde und den Abstand zwischen Trades. Der Kill-Zustand überlebt einen Neustart, stellt offene Positionen auch danach glatt und löst sich nur mit der Bestätigung `MIKRO-NEUSTART`. Im Panel gibt es dafür **Notaus** und **Neu scharf**.

Der Dienst kann die Politik beim Start selbst aktivieren (`python app.py --microtrade` oder `[microtrade] autostart = true`). Danach läuft sie ohne Eingriff. Jede Antwort trägt `paper_only: true` und `order_permission: false`: Es gibt keinen Schlüssel, keine Börsen-API und keinen Orderpfad. „Vollautonom“ heißt hier autonom auf dem internen Ledger, nicht autonom am Markt. Bedienung, Grenzen und die fehlenden Nachweise für Echtgeld stehen in [docs/MICROTRADE.md](docs/MICROTRADE.md).

## Weltmärkte, neue Strategien und Wahrscheinlichkeit

Spreadwerk beobachtet neben den EUR-Kryptobörsen **56 Instrumente weltweit**: US- und europäische Aktien (u. a. NVIDIA, Apple, SAP, ASML, LVMH), Indizes (S&P 500, Nasdaq 100, DAX, Nikkei), Rohstoffe (Gold, Silber, Öl, Kupfer) und Devisen. Die Tagesdaten kommen ohne Schlüssel von Yahoo Finance, liegen split- und dividendenbereinigt in einem begrenzten lokalen Zwischenspeicher (`data/global`, 10 MB) und sind über `GET /api/global` abrufbar.

Drei kausale Strategiefamilien sind neu – **ATR-Supertrend**, **duales Momentum** und **Volatilitäts-Squeeze** –, dazu eine **Cross-Asset-Rotation** (Top 5 nach 120-Tage-Momentum, Umschichtung alle 21 Tage). `tools/global_backtest.py` prüft alle zwölf Familien auf allen Märkten mit identischen Kosten, Stresskosten, Block-Bootstrap und **Benjamini-Hochberg-Korrektur**, damit die schönste Zufallsrendite nicht als Können durchgeht. Zusätzlich wird ein unberührtes 25-%-Holdout getestet.

Der gemessene Lauf (21.11.2026, zehn Jahre) ergab **0 nach FDR qualifizierte Märkte** und eine leere Beobachtungsliste. Drei Holdout-Kandidaten wurden anschließend separat geprüft – EUR/CHF, Hang Seng und Siemens – und **keiner bestand**. Die Rotation erzielte über 111 Perioden à 21 Tage +1.590,68 % bei 74,3 % Drawdown – keine Echtgeldbasis.

Der **anchored 10-Jahres-Walk-Forward** (`tools/anchored_walk_forward.py`, 56 Märkte, 84 Monate außerhalb der Auswahl, 30 bp Wechselkosten) wählt monatlich nur Familien, die zuvor 504 Tage positiv waren: **+14,31 %**, CAGR 1,93 %, DD 10,7 %, P(Edge) **0,0** – gegen passives Halten **+221,58 %** (CAGR 18,16 %). Auch die festen Familien bleiben unter Passiv; `supertrend` ist mit +88,89 % (CAGR 9,51 %, DD 10,96 %) nur ein Papier-Kandidat. Die **Bot-Größenrechnung** (`bot_sizing.py`) empfiehlt aus 10 Familien 2 Sleeves (Ø-Korrelation 0,58, effektive Breite 1,61): bei 100 € je 40 € Supertrend/Bollinger und 20 € Reserve. Das ist eine In-Sample-Zuteilung, kein Vorteilsnachweis. Im Roster hängt an jeder Familie ein KI-Prüfpfad (LightGBM/LSTM/PPO/FinBERT), markiert als `advisory_only`: Die Modelle sind nicht pro Weltmarkt trainiert und haben kein Orderrecht. Details stehen in der [Übergabe](docs/AGENT_HANDOFF.md).

**Zwanzig Prüfungen (21.11.2026):** Die ECB-Referenzkurse sind jetzt als primäre EUR-Quelle verdrahtet (strikt vor dem Handelsbar, 5 Tage für TARGET-Feiertage, Yahoo nur als gekennzeichneter Fallback); die fünf FX-Preisreihen bleiben lückenhaft und `data_quality=gap`. Krypto-Spreads sind über den öffentlichen Binance-EUR-Buch mit **2,68 bp** gemessen, Aktien/Indizes/Rohstoffe/Devisen bleiben statisch. Die **Rotation** besteht die harte Prüfung nicht: Bei 2× Kosten verliert sie **1.124,18 pp** gegen Gleichgewichtung, der Drawdown bleibt 74,2 %, der Holdout bringt **−4,72 %**, die Kapazität 629.563 € (nur Aktien/Krypto). **Benchmark-Reset:** Beta 0,341, aber Policy +14,31 % gegen same-beta +51,88 % und vol-matched +62,61 % – alle Exzesse negativ. **PEAD** war der einzige neue Kandidat: 201 Tagescluster, +2,30 % Marktüberschuss, P 0,9845. Der Random-Entry-Placebo ist mit 500 Ziehungen nicht schlechter (p **0,381**); je Symbol nicht überlappend bleiben +1,45 %, global **−0,17 %**. Damit ist `candidate=false` und der Kandidatenstatus zurückgenommen. **Pairs** 64 Kandidaten, 41 mit Trades, 0 bestanden und jetzt mit **100 bp Borrow p. a.** auf der Short-Seite; die Sensitivität mit 0/300 bp ändert das Urteil nicht (jeweils 0 bestanden); **Overnight/Auktion** 40.380 Proxy-Trades, 0 echte Fills, `proxy_only`; **Options-Skew/VRP** und **Earnings-Ton** bleiben `insufficient_data`; **Qualität** 17 US-Titel, 120 Monate, **−95,91 %**, `candidate=false`. **Lead-Lag** 0/38, **News-Gate** ohne Wirkung, **Meta-Labeling** gepoolt 0/6 verbessert, **Commodity-Carry** ohne Kurvenquelle, **Survivorship** ohne Delisting-Daten, **Forward-Test** 0/30 Trades. Ein Schwarm-Holdout-Sieger erscheint in API, Oberfläche und Bericht ausdrücklich als **nicht freigegeben** (`approved=false`, `promotion_allowed=false`); `qualified` allein ist kein Orderrecht. SEC-/ECB-Caches prüfen Quelle und `fetched_at` statt der Datei-Mtime, damit ein berührtes altes JSON nicht als frisch gilt. **Risk-Managed Rotation** (15 % Vol-Ziel, 15 % Drawdown-Stopp, vorab registriert): Drawdown 74,2 % → **24,6 %**, aber bei 20 bp **−2.609,76 pp** gegen Gleichgewichtung; `changes_failed_verdict=false`. **Deflated Sharpe** über 164 Trials: Rotation 0,351, PEAD 0,318. **Ein Klick** auf „Alles trainieren“ startet jetzt den Autopilot-Zyklus mit Datenprüfung, Training, Validierung, Research-Gates, Schwarm, Papiermodus und KI-Review (auch bei geschlossener Börse auf Historien; frische Quotes fließen in die Folgezyklen); die Gates laufen über `tools/research_gates.py`, die Retention behält 100 Zyklen/2.000 History-Zeilen. Der vollständige Lauf am 21.11. endete nach **80 Minuten mit READY (12/12 Jobs, 0 Fehler)**: 848 Märkte trainiert, 0 walk-forward qualifiziert, 555 Schwarm-Märkte mit 0 bestandenen Holdouts, Papierkonto 249,46 € bei 0 Trades. Der beste Research-Kandidat BREVEUR bleibt **nicht freigegeben**. Details, Befehle und Grenzen: [Forschungsstand](docs/RESEARCH_2026-11-21.md). Nichts davon hat Orderrecht.

```powershell
.\\.venv\\Scripts\\python.exe -X utf8 tools\\global_backtest.py --refresh
curl.exe http://127.0.0.1:8766/api/global
curl.exe http://127.0.0.1:8766/api/news
```

**Nachtrag 22.11.2026:** Spot und Perp werden jetzt parallel mit `pair_id`/`skew_ms` erfasst; der letzte 300-s-Lauf lieferte 333 Paare (Median 29 ms, p95 59 ms, 1 Ausreißer verworfen, 332 gültige Paare, Maker-Report p95 **62 ms**, `same_moment=true`). Mit realistischen Binance-Gebühren (Regular 10/2 bp, BNB 7,5/1,8 bp) bleiben **0** Reduced-Carry-Kandidaten; die 3 Kandidaten bei 2/2 bp sind ausdrücklich Annahme und **nicht freigegeben**. Der Paper-Forward-Test für BTC/ETH/XRP ist registriert; `forward_refresh.py` aktualisiert ihn täglich um **00:15 UTC** und meldet Abbrüche, ohne etwas zu promoten. `tools/orderbook_capture.py --hours 24 --keep-days 30` sammelt Paar-Evidenz über Wochen statt nur fünf Minuten. Details: [RESEARCH_NEXT_2026-11-22.md](docs/RESEARCH_NEXT_2026-11-22.md) und [Review/Lauf](docs/REVIEW_AND_RUN_2026-11-22.md).

**Oberfläche:** Ruhiges helles Design ohne Neon, ab 1180 px ein einziger Bildschirm ohne Seitenscrollen. **Aufgeräumt** zeigt links das eine Spielgeldkonto, Aktivität und Research-Status, rechts Kurschart und Börsen; **Profi** ergänzt Weltmärkte, News-Band, Chartdetails und Systemstatus. Alle Detailfelder sind zusätzlich einklappbar. KI-generierte Bulletins werden bewusst weder als Nachricht noch als FinBERT-Trainingslabel verwendet.

## Installation (Release 1.0)

Ein frischer Windows-Rechner braucht Python 3.11+ und WebView2. Danach:

```powershell
# Installer: venv, Abhängigkeiten, Verknüpfung, Autostart, Start
powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1

# oder Doppelklick auf Install-Spreadwerk.cmd
```

Ohne Installation, nur ansehen:

```powershell
.\.venv\Scripts\python.exe app.py --demo
```

Die Demo startet **ohne Netz** mit festen Kursen, 100 € Guthaben und einem
leeren Konto. Das echte Ledger bleibt unberührt.

Betrieb prüfen:

```powershell
.\.venv\Scripts\python.exe tools\ops.py --status
.\.venv\Scripts\python.exe tools\ops.py --doctor
```

`--status` zeigt Dienst, letzten Tick, Watchdog, Autostart und die
vorab registrierte Politik mit Hash. Die vollständige Anleitung steht in
[docs/OPERATIONS.md](docs/OPERATIONS.md).

## Start

1. **Windows-Desktop**: Doppelklicke auf `Spreadwerk.cmd` (öffnet WebView2-Fenster und lokalen Dienst unter `http://127.0.0.1:8766`; Port `8765` bleibt bewusst frei).
2. **Browser / WebApp (PWA)**: Starte `./Spreadwerk.cmd --browser` oder `python app.py --open`. Über `/manifest.webmanifest` lässt sich das Dashboard als eigenständige Desktop- oder Android-WebApp installieren.
3. **ML-Umgebung**: Für LightGBM, PyTorch LSTM, FinRL/PPO und FinBERT einmalig `Spreadwerk-ML.cmd` ausführen (Python 3.12 CPU in `.venv-ml`).
4. **Getrennte Vorschau**: `Spreadwerk.cmd --port 8767 --data-dir data/preview` nutzt einen eigenen Datenordner, ohne die Hauptinstanz zu stören.

**Weiterlesen** · [Training & Daten](docs/ML_LAB.md) · [Anbieter & Agenten](docs/OPENCLAW.md) · [Strategie-Schwarm](docs/SWARM_LAB.md) · [Agent-Skills](.agents/skills/README.md) · [Profitabilitätsplan](docs/PROFITABILITY_PLAN.md) · [Übergabe](docs/AGENT_HANDOFF.md)

## Ein Spielgeldkonto & Ausführungsprüfung

- **Ein Konto (`data/paper-multi-live.db`)**: Das sichtbare PaperLive-Konto ist der einzige Handelsbestand. Equity, PnL, Cash, Positionen, Abschlüsse und Kontoverlauf kommen aus diesem Ledger. Der Handelsknopf im Kopf startet und stoppt genau dieses Konto.
- **Kein Zweitkonto**: Der ältere Arbitrage-Ledger (`data/paper.db`) bleibt nur als Markt-Scanner für Chancen und Kostenfilter aktiv (`running=False`); sein Guthaben wird nicht mehr als Konto angezeigt und nicht mit dem Spielgeldkonto vermischt. Die Historie bleibt unangetastet.
- **Ausführungsprüfung (`data/qualification-v1.db`)**: Prüft BTC/EUR zwischen Binance und Bitvavo als separate Prüfstrecke (kein eigenes Handelskonto) und blockiert die Echtgeld-Schleuse bei zu wenigen positiven Umläufen.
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
- **5-Gate Echtgeld-Schutzschleuse (`live_gate.py`, `POST /api/live-gate`)**: Prüft objektiv `>= 3` verifizierte Trainingsläufe, bestandene Walk-Forward-Qualifikation, `>= 5` positive Umläufe in der Ausführungsprüfung, Drawdown `< 5,0 %` sowie manuelle Bestätigung (`"ECHTGELD-FREIGABE"`) inkl. Not-Aus-Kill-Switch. Das System bleibt unabhängig davon dauerhaft auf `mode == "PAPER_ONLY"`.

## KI-Anbieter, Rollenverteilung, OpenClaw & Agenten-API

Unter **KI-Anbieter** (`#providers`) lassen sich Schlüssel im Klartext eingeben, mit **Nur speichern (Schlüssel sichern)** (`activate=false`) auch ohne vorab gewähltes Modell per Windows-DPAPI verschlüsseln und drei spezialisierten Rollen (`POST /api/providers/role`) zuweisen:

- **Schnelle Live-Entscheidung (`fast_decision`)**: z. B. Ollama (`qwen3:4b-instruct-2507-q4_K_M`), OpenClaw Gateway, Bionic oder LM Studio.
- **KI-Training & Coach (`trainer`)**: z. B. **OpenRouter** (`https://openrouter.ai/api/v1`, `:free`-Tagging, `openrouter/free`), **FreeLLMAPI** (`http://127.0.0.1:31415/v1`, lokale Software, editierbare URL, `auto`), NVIDIA NIM, Groq, Kilo AI Gateway, OmniRoute, OpenAI, Gemini oder Anthropic.
- **Markt-/News-Analyst (`analyst`)**: Ergänzende Auswertung & Fallback für Coach-Analysen.

### MCP & Loopback-API für Agenten

- **MCP (OpenClaw, Freebuff, Codex, Claude)**: Bereitgestellt durch `openclaw_mcp.py` und vorkonfiguriert in [`.agents/mcp.json`](.agents/mcp.json). Zusätzlich serviert das Dashboard denselben Werkzeugkatalog als **Streamable HTTP** unter `POST http://127.0.0.1:8766/mcp`; OpenClaw wird global über `openclaw config set mcp.servers.spreadwerk …` angebunden. Einrichtung siehe [docs/OPENCLAW.md](docs/OPENCLAW.md).
- **OpenClaw-Rollen (`openclaw_bridge.py`)**: Spreadwerk startet mit dem Dienst eine lokale OpenAI-kompatible Brücke auf `http://127.0.0.1:18790/v1`. Die Modelle `openclaw/fast`, `openclaw/trainer` und `openclaw/analyst` führen je einen `openclaw infer model run --local`-Aufruf aus und sind den Rollen `fast_decision`, `trainer` und `analyst` zugewiesen; Modell/Agent stehen in `[openclaw]` der `config.local.toml`. Damit bewertet OpenClaw Trainingsläufe (`POST /api/strategy/coach`) und Live-Entscheidungen, ohne dass Gateway-Token in Spreadwerk liegen.
- **OpenAI- & Anthropic-kompatible Endpunkte (Port `8766`, Loopback `127.0.0.1`)**:
  - `GET /v1/models` (`spreadwerk-operator`, `spreadwerk-ml-lab`, `spreadwerk-arbitrage`)
  - `POST /v1/chat/completions` (OpenAI-kompatibel)
  - `POST /v1/messages` (Anthropic-kompatibel)

### Respan Gateway (lokal, in-process)

`respan_bridge.py` startet das Open-Source-[Respan Gateway](https://github.com/respanai/respan-gateway) mit dem Spreadwerk-Dienst. Es lauscht ausschließlich auf `127.0.0.1:18795`, und sein OpenAI-kompatibler Endpunkt erscheint als Anbieter **Respan Gateway (lokal)** (Voreinstellung `[respan]` in `config.toml`). Damit laufen die Trainings-Auswertung (`POST /api/strategy/coach`) und jede andere Rolle über das Gateway, das Routing, Modell-Aliase und Fallbacks selbst übernimmt, z. B. `[routes."spreadwerk-trainer"]` auf zwei Anbieter. Spreadwerk speichert für diese Rolle keinen Schlüssel; die bisherigen Anbieter und Rollen bleiben unverändert.

- **Installation**: `pip install --only-binary=:all: respan-gateway==0.3.0` (steht in `requirements.txt`, Python 3.10+).
- **Schlüssel**: entweder eine `gateway.toml` mit `env:NAME`-Verweisen (`[respan] config = "gateway.toml"`, relativ zum Projektordner) oder die üblichen Umgebungsvariablen `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`. Nichts davon gehört in `config.toml` oder ins Dashboard.
- **Ohne Schlüssel oder Paket**: der Papierdienst startet unverändert weiter, nur die Gateway-Rolle bleibt aus. `GET /api/providers` meldet dann `"gateway": {"running": false, "reason": "…"}` mit dem konkreten Grund (deaktiviert, Port, fehlendes Paket, fehlende `gateway.toml` oder fehlender Umgebungsschlüssel).
- **Prüfen**: `python tools/respan_smoke.py --fixture` (lokaler Fixture-Provider, kein Schlüssel) oder `python tools/respan_smoke.py --model <modell>` gegen das eigene Gateway; die Tests laufen mit `python -m unittest tests.test_respan_bridge -v`.
- **Beobachtet am 20.11.2026 (Fixture-Lauf)**: `/v1/models` lieferte `fixture-chat` und den Alias `spreadwerk-trainer`; die Coach-Auswertung über `/api/strategy/coach` kam mit `KEEP_PAPER` über die Route `spreadwerk-trainer -> fixture/fixture-chat` zurück, und `tests.test_respan_bridge` lief mit 4 Tests grün. Ein echter Provider-Aufruf war in diesem Lauf nicht möglich, weil keine Provider-Schlüssel in der Umgebung lagen; er ist damit **nicht** verifiziert.
- **Neustart**: Das Gateway startet mit dem Dienst, also `Spreadwerk.cmd` beenden und erneut starten. Ein einzelner Lauf ohne Dienst endet mit dem Skript.

### Nace Drex (kalibrierte Entscheidungen, `nace_drex.py`)

`nace_drex.py` schickt einen Fallzustand und typisierte Fragen (`noul`, `choice`, `score`) an die Nace-Drex-Entscheidungs-API (`POST https://console.nace.ai/v1/systemone`) und routet auf den zurückgegebenen Wahrscheinlichkeiten je Option. `review_case()` stellt einem Paper-Fall die drei Fragen `paper_entry`, `next_role` und `conviction` und liefert daraus eine Route (`risk_review`, `research_queue`, `trainer_queue`, `wait`) sowie `enter_paper`; unter der Schwelle bleibt es bei `wait`. `order_permission` ist immer `False`, es wird nie eine Order ausgelöst.

- **Schlüssel**: `NACE_API_KEY` aus der Umgebung, niemals im Quelltext. `.env.example` deklariert die Variable leer und dokumentiert nur; Spreadwerk liest keine `.env`-Datei. Setzen mit `$env:NACE_API_KEY = "nace_sk_..."`.
- **Modell**: `models()` listet die für den Schlüssel verfügbaren Modelle über `GET /v1/models` und prüft den Schlüssel ohne Guthabenverbrauch; `decide()` und `review_case()` senden standardmäßig `drex-latest`.
- **Prüfen**: `python -c "import nace_drex; print(nace_drex.models())"`; die Tests laufen mit `python -m unittest tests.test_nace_drex -v`.

## Verifikation

```powershell
python -m unittest discover -s tests -v
node --check static/app.js
node --check static/workbench.js
```

Weitere Hinweise zur Übergabe stehen in [docs/AGENT_HANDOFF.md](docs/AGENT_HANDOFF.md).
