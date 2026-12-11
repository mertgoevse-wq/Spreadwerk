# TODO · Spreadwerk

Stand 19. November 2026. Diese Liste ist die Arbeitswarteschlange für Menschen und Agenten.
Nach größeren Änderungen `python tools/project_graph.py` ausführen und die Projektkarte lesen.

## Erledigt in diesem Lauf
- [x] Trainingslauf blieb nach `phase=complete` auf `running`: Pipe-Abbruch + Status-Fix.
- [x] Ein-Klick-Plan: Kern-Warmup zuerst, danach Vollhistorie, tiefer Archivlauf erst am Ende.
- [x] „Training stoppen“ beendet nur eigene Pipeline-Arbeit (`cancel_owned`).
- [x] Gemockter Everything-Kettentest ohne Downloads (237 Tests grün).
- [x] Regime-Gate gegen Long-Einstiege im Abwärtstrend + Volatilitäts-Sizing.
- [x] Projektkarte `docs/PROJECT_GRAPH.json` und `docs/PROJECT_GRAPH.md` erzeugt.
- [x] Roadmap mit Nutzen/Aufwand-Rangliste: `docs/ROADMAP.md`.
- [x] **Lokaler Koordinator**: `local_ai.py` steuert Ollama (`qwen3:4b-instruct-2507-q4_K_M`,
      Q4_K_M), validiert den Plan gegen ein geschlossenes JSON-Schema und hängt die
      Rollenaufträge an den Rat. Echt verifiziert: gültiger Plan in Deutsch.
- [x] **OpenClaw-Runtime**: `openclaw_runtime.py` meldet CLI 2026.11.1, Config und
      Brückenmodelle; echter Prompt über `openclaw/fast` beantwortet. Gateway bleibt
      bewusst Sache von `openclaw gateway install` (State-Lock).
- [x] **Multi-Quote live**: `multi_quote_live.py` + `tools/multi_quote_live.py` führen
      kleine Papier-Tickets aus dem laufenden `/api/state`-Stream in getrennten
      EUR/USDT/USDC-Beständen aus; FX-Gebühr wird korrekt vorfinanziert.
- [x] **CUSUM/Dollar-Bars**: `strategy_bars.py` (kausal, getestet).
- [x] **Kointegration**: `pairs.py` mit Engle-Granger-Näherung **plus** Half-Life-Gate;
      zwei glatte, unabhängige Trends werden nicht mehr als Paar akzeptiert.
- [x] **Walk-Forward**: `walk_forward.py` + `tools/walk_forward_all.py` über alle Märkte,
      identische Kosten, Kill-Linie, Triple-Barrier-Pflichtsample und Korrelationsgate.
- [x] **YouTube-Fallback**: `tools/transcript_fallback.py` lädt Untertitel per yt-dlp
      (anderer Request-Pfad als die blockierte Transcript-API).

## Jetzt / als Nächstes
- [x] **FinBERT live**: Reuters-/Markt-Feeds über Google News, 60-s-Abruf, Auto-Fine-Tuning ab 30
      neuen Labels. Live verifiziert: CoinDesk, Cointelegraph, Reuters Crypto, Reuters Markets = `ok`.
- [x] **Fine-Tuning entkoppelt**: privater Temp-Korpus statt `ArchiveStaging`; kein
      `research.lock`; Labels aus echter Kursreaktion (30 min, 20 bp) statt Modell-Scores.
      Das lokale `finbert-local` wird für neue Live- und manuelle Scores verwendet.
- [ ] **Live-Abnahme FinBERT**: 30 Reaktionslabels sammeln und Manifest/Accuracy prüfen.
- [x] **Breites Universum**: `broad_universe.py` + `GET /api/universe/broad`; live 351
      liquide Märkte (5 EUR, 290 USDT, 56 USDC), EUR-Umrechnung und Budget-Aufteilung.
      CLI: `python tools/broad_scan.py --budget 1000 --limit 20`. USDT/USDC sind Research,
      keine EUR-Ausführung.
- [x] **Breite Papierausführung**: `multi_quote_paper.py` mit getrennten EUR-/USDT-/USDC-
      Beständen, FX-Umtausch, Teilverkäufen und Budgetaufteilung. Demo: 20 Positionen aus
      1.000 EUR. Noch nicht an Live-Stream/Autopilot angeschlossen; Grenzen in
      `docs/EXECUTION_LIMITS.md`.
- [x] **Bot-Netzwerk**: `bot_network.py` mit Research-/Risiko-/Trainer-/Kritiker-Rolle,
      JSONL-Bus, Mehrheitsentscheid und ohne Orderrecht; Test mit gefälschtem Router.
      Als beratender Schritt in `ai_review` der Ein-Klick-Pipeline verdrahtet.
- [x] **FinBERT-Integrationstest**: echter kleiner Reaktionskorpus, CPU-Fine-Tuning,
      danach Live-Batch nachweislich mit lokalem Modell; Archiv-Lock unverändert.
      Opt-in: `SPREADWERK_FINBERT_INTEGRATION=1`.
- [ ] **FinBERT-Live-Abnahme**: weiter 30 echte Reaktionslabels sammeln; der Integrationstest
      beweist den Mechanismus, nicht die Prognosegüte auf Live-Daten.
- [ ] **FinRL/PPO**: Im Everything-Lauf trainieren; Reward, Checkpoint-Auswahl und
      Consistency-Gate aus der Video-Recherche dokumentieren.
- [ ] **Vorhersage-Schicht**: LightGBM + LSTM + PPO + FinBERT zu einem nachvollziehbaren
      BUY/SELL/HOLD-Signal mit Konfidenz bündeln; erst Paper, nie automatisch Echtgeld.
- [x] **Video-Transkripte**: 3-h-Kurs (79.713 Wörter) vollständig geparst; 19 weitere
      Transkripte geladen und gescreent; Erkenntnisse in `docs/VIDEO_RESEARCH_2026-11.md`.
- [ ] **Restliche Videos**: 60× keine englische Spur, 18× IpBlocked, 2× deaktiviert;
      mit yt-dlp und alternativen Sprachen erneut versuchen. 100 neue Kandidaten fehlen noch.
- [x] **Kill-Linien & Korrelation**: `strategy_risk.py` (1,5× Test-Drawdown, 30-Trade-
      Verlustserie, |Korrelation| > 0,6) mit Tests; Registry-Anbindung offen.
- [x] **Triple-Barrier + Nachbartest**: `strategy_validation.py` mit Ziel-, Stop- und
      Zeitbarriere sowie Nachbarstabilität; Anbindung an Tagesmodelle offen.
- [x] **Strategie-Bibliothek erweitert**: RSI-Reversion, Bollinger-Bands und MACD zusätzlich
      zu Momentum, Mean Reversion, Donchian, Imbalance und Spread-Regime; einheitlich mit
      Kosten und Ausführung am nächsten Open verglichen.
- [ ] **Strategie-Backtest über alle 351 Märkte**: der breite Scan und die Aufteilung stehen,
      aber ein vollständiger historischer Lauf je Markt ist noch nicht durchgeführt.
- [ ] **Projektkarte**: `docs/PROJECT_GRAPH.json` nach jedem Strukturumbau neu erzeugen.
- [ ] **UI schlank halten**: Keine neuen Knöpfe; Details in vorhandenen Klappbereichen.
- [ ] **Laufzeit**: Vollhistorie über ~1049 Marktschritte dauert rund 10 h; währenddessen
      keine zweiten Trainingsläufe auf demselben Datenordner starten.

## Offene Beobachtungen
- Der tiefe `archive_tail`-Lauf startet nach dem Zyklus und blockiert die Pipeline nicht.
- Der Trainingsbericht wird erst nach `archive_tail` geschrieben, damit alle Ergebnisse enthalten sind.
- FinBERT-Fine-Tuning läuft auf der CPU und kann die Live-Scores für einige Minuten pausieren.
- Nach jedem Neustart von Port 8766 den alten Zyklus stoppen, bevor ein neuer gestartet wird.

## Erledigt am 20. November 2026
- [x] **Ein-Klick-Start:** `Spreadwerk-Paper.cmd` und der Knopf
      **Koordinator + Papier-Ticks** (`POST /api/paper-live`) starten den lokalen
      Koordinator und die Papier-Ticks; 20 % Reserve bleiben erhalten.
- [x] **Eine Backtest-Engine:** `walk_forward.simulate` delegiert an
      `model_portfolio.replay`; `tools/engine_equivalence.py` belegt 0 Abweichungen.
- [x] **Freie Modelle:** NVIDIA-NIM-Nemotron als `free_tier` angebunden (echter
      200er-Aufruf), Kilo-Free-Modelle liefern jetzt Text statt Denkprotokoll.
      Rollen: FreeLLMAPI / NIM Lightning / Kilo Lightning.
- [x] **Aufgeräumt:** 632 MB ungenutzte OpenClaw-npm-Installation, Proof-Ordner,
      alte Vorschau-Datenbank und `__pycache__` entfernt (`data` 858 → 223 MB).
- [ ] **OmniRoute:** blockiert, weil `STORAGE_ENCRYPTION_KEY` für die vorhandene
      `~/.omniroute/storage.sqlite` fehlt; Schlüssel wiederherstellen, dann Profil
      auf `http://localhost:20128/v1` anlegen.
- [x] **Hängender Trainingsjob:** `_history` fing nur `OSError`; ein toter Lesethread ließ
      `history.status` auf `running` und den Autopilot bis zu 72 h warten. Kinder laufen
      jetzt mit `-X utf8`, Pipes lesen `errors="replace"`, nach `complete` gilt ein 90-s-Limit,
      unerwartete Fehler setzen `status="error"`, und `_wait_models` bricht bei totem Worker
      sofort ab. 306 Tests grün.
- [ ] **Walk-Forward:** 8 Märkte, 0 qualifiziert; nächster Schritt sind mehr
      Märkte und ein Vergleich der Faltungen gegen die Kostenstressstufe.

## Erledigt am 11. Dezember 2026
- [x] **Vollautonomer Mikrohandel:** `microtrade.py` handelt das bestehende
      Spielgeldkonto mit kleinen Tickets (2 %, 1–25 €) aus einem kausalen
      Tick-z-Wert. Harte Grenzen: Tagesverlust 3 %, Kill-Drawdown 10 % mit
      Glattstellung, 25 Positionen, 60 % Exposure, 60 Einstiege/Stunde,
      Mindestabstand, Cooldown nach Stop. Zustand und Kill-Sperre überleben
      den Neustart; ein gesperrter Bestand wird auch danach glattgestellt.
- [x] **Produktoberfläche:** `POST /api/microtrade` (start/stop/kill/reset),
      `GET /api/state` → `microtrade`, Panel „Mikrohandel“ in den Kontodetails,
      CLI `tools/microtrade.py` und Autostart über `app.py --microtrade` bzw.
      `[microtrade] autostart`. Im Panel gibt es Notaus und „Neu scharf“.
- [x] **Tests und Dokumentation:** 25 Engine-Tests plus vier Dienst-Tests in
      `tests/test_microtrade.py` und `tests/test_microtrade_service.py`;
      [MICROTRADE.md](docs/MICROTRADE.md) beschreibt Betrieb, Grenzen und die
      fehlenden Echtgeld-Nachweise.
- [ ] **Mikrohandel-Messwoche:** eine Woche unbeaufsichtigt laufen lassen und
      mit `tools/microtrade.py --report` gegen Cash und passives Halten
      vergleichen. Danach über Parameter entscheiden, nicht vorher.

## Erledigt am 22. November 2026
- [x] **Dashboard aufgeräumt:** zwei Ansichten **Aufgeräumt/Profi**, Detailfelder
      in `Kontodetails`/`Systemstatus`, News und Weltmärkte nur im Profi-Modus.
- [x] **Ein Spielgeldkonto:** PaperLive ist das einzige sichtbare Konto; der alte
      Arbitrage-Ledger ist ein schreibgeschützter Scanner, die Prüfstrecke kein Konto.
- [x] **Gepaarte Spot/Perp-Snapshots:** beide Legs gleichzeitig, `pair_id`,
      `pair_ts`, `leg_ts`, `skew_ms`; Maker-Budget verlangt Same-Moment-Gate.
- [x] **Realistische Spot-Maker-Gebühren:** Regular 10 bp / BNB 7,5 bp;
      Reduced-Kandidaten bestehen damit nicht (0 realistisch, 0 Promotion).
- [x] **Paper-Forward-Test:** drei Reduced-Kandidaten vorab registriert, feste
      3/3-bp-Annahme, realistische 8,5/2,8-bp-Überlagerung, CUSUM und Abbruchregeln;
      Status `waiting_for_data`, 0 Trades, keine Freigabe.
- [x] **Täglicher Forward-Refresh:** `forward_refresh.py` läuft im Dienst um
      **00:15 UTC**, schreibt `data/backtests/carry-forward.json` und den
      Zustand `data/forward-test/refresh-state.json`; Abbrüche und Fehler werden
      sichtbar, Retry nach 30 Minuten. Erster Lauf 22.11. 15:58 UTC:
      `waiting_for_data`, 0 Trades, nächster Lauf 23.11. 00:15 UTC.
- [x] **Review 93eb7c7:** Live-Gate und Autopilot lesen jetzt PaperLive statt
      des eingefrorenen Ledgers; `_activate` startet den PaperLive-Motor; der
      tote KI-Routenpfad und der implizite Paper-Start über `/api/optimize`
      sind entfernt. Details: [REVIEW_AND_RUN_2026-11-22.md](docs/REVIEW_AND_RUN_2026-11-22.md).
- [x] **Kontinuierliche Paar-Aufzeichnung (erster Baustein):**
      `tools/orderbook_capture.py --hours 24 --keep-days 30` zeichnet wiederholt
      auf und verwirft alte Zeilen; Prune-Test vorhanden. Noch nicht im
      Dauerbetrieb gestartet.
- [ ] **Historische Orderbuch-Historie:** weiterhin die größte Lücke für echte
      Maker-Fills; die neue Stichprobe ersetzt keine Handelshistorie.
- [ ] **Paper-Fill-Audit:** PaperLive-Trades gegen das konservative Queue-Modell
      prüfen, sobald genug Trades und Paar-Snapshots im selben Fenster liegen.
- [ ] **Tageskerzen-Cache für die Vollhistorie:** `training_market()` lädt jeden
      der 1050 Märkte bei jedem `everything`-Lauf neu, weil die Staging-Daten
      nach dem Cleanup fehlen. Ein begrenzter, punkt-in-Zeit-fähiger Cache würde
      den 14–15-Stunden-Lauf reproduzierbar und deutlich kürzer machen.
