# Übergabe an Antigravity, Gemini und Freebuff

## Release 1.0, Dauerbetrieb und Vorab-Registrierung (12. Dezember 2026)

**Arbeitsbaum:** `main`. Modus unverändert `PAPER_ONLY`.

- **Version 1.0.0.** `version.py` ist die einzige Quelle. `GET /api/health`
  liefert `version`, `name`, `data_dir`, `started_at`, `uptime_s`, `last_tick`,
  `last_tick_age_s`, `demo`, `database_ok`, `disk_free_mb` und die
  Vorab-Registrierung. Der Footer zeigt Version und Tick-Alter.
- **Dauerbetrieb seit 12.12., 22:39.** `tools/watchdog.py` startet `app.py`
  und prüft ihn alle 15 s; Hänger werden über `data/ops/heartbeat.json`
  erkannt (alt > 120 s). Autostart:
  `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Spreadwerk Dienst.cmd`.
  Status: `tools/ops.py --status`, Vorflug: `--doctor`.
- **Eine Politik vorab registriert:** `microtrade-z1`, Hash
  `2e2ed8f034e0c22b87d8dbbf29f4bca2068bbfbed5b5144a71389081e60f6c35`
  (SHA-256 über kanonisches JSON), Lauf 12.12.2026 bis 11.01.2027 oder
  60 Politik-Trades. `tools/preregister.py --status` prüft Datei und
  `config.toml`. Details: `docs/PREREGISTRATION_MICROTRADE.md`.
- **Alttickets getrennt.** Die 90 Positionen aus dem alten 1-€-Loop werden
  übernommen und geschlossen, zählen aber mit `adopted: true` nicht als
  Politik-Trades. `microtrade.stats()` trennt `policy_trades` und
  `inherited_trades`.
- **Release-Hülle:** `LICENSE`, `NOTICE`, `.github/workflows/ci.yml`,
  `install.ps1`, `Install-Spreadwerk.cmd`, `uninstall.ps1`, `CHANGELOG.md`.
- **Demo:** `app.py --demo` nutzt `demo/`, feste Kurse und startet weder
  Modelle noch Weltmärkte, Autopilot oder Forward-Refresh. Geprüft: 100 €
  Cash, 0 Positionen, 0 Trades, `demo: true`.
- **50 Verbesserungen:** `docs/IMPROVEMENTS_2026-12-12.md`.
- **Betrieb:** `docs/OPERATIONS.md`. Tests für Ops, Registrierung, Demo und
  Health: `tests/test_ops.py`, `tests/test_preregistration.py`,
  `tests/test_demo_mode.py`, `tests/test_health.py`.

## Release- und Profitanalyse (12. Dezember 2026)

**Arbeitsbaum:** `main`, kein Push. Modus unverändert `PAPER_ONLY`.

Die Analyse steht in [RELEASE_AND_PROFIT_2026-12-12.md](RELEASE_AND_PROFIT_2026-12-12.md).
Kurz: der Dienst ist aus und die Sperrdatei verwaist; letzter Papier-Trade am
22.11., 20:19. `forward_test.py --status` meldet **21/182 Tage, 9/30 Trades,
+0,1632 %** – die neun Trades stammen aus dem alten 1-€-Sammel-Loop, nicht aus
einer registrierten Politik. Der Carry-Forward-Test steht bei 0/6.
`data/microtrade-state.json` fehlt, also lief der Mikrohandel nie. Gesamtsuite
am 12.12. geprüft: **687 Tests, 2 übersprungen, OK** (142 s). Das Konto hat
1.348 Trades mit 1,92 € Gebühren auf 1.921 € Nominal erzeugt; Equity ≈ 97 € zu
Einstand bei 99,53 € Einzahlung. Empfehlung: Release-Hülle (Version, Lizenz,
CI, Installer, Demo-Ordner, Backup/Export, Migration) und ein einziges vorab
registriertes Handelsexperiment mit gleicher Exposition als Benchmark; kein
Echtgeld.

## Vollautonomer Mikrohandel als Produkt (11. Dezember 2026)

**Arbeitsbaum:** `main`, kein Push. Der Modus bleibt `PAPER_ONLY`.

- **Neues Modul `microtrade.py`:** autonome Mikro-Politik auf dem bestehenden
  Spielgeldkonto. Signal ist ein kausaler z-Wert der letzten 20 Ticks
  (Einstieg ab −1,5), Ticket 2 % des Eigenkapitals (1–25 €), Ausstieg über
  Take-Profit 120 bp, Stop 90 bp, Zeitstopp 900 s oder Rücksprung. Long-only,
  EUR, ein Ticket je Symbol, nur frische Zwei-Seiten-Kurse bis 40 bp Spread.
- **Harte Grenzen:** Tagesverlust 3 % sperrt Einstiege bis zum nächsten
  UTC-Tag; Kill-Drawdown 10 % sperrt und stellt glatt; 25 Positionen; 60 %
  Exposure; 60 Einstiege je Stunde und 400 je Tag; 15 s Mindestabstand;
  60 s Cooldown nach Stop. Kill-Zustand und Zähler liegen in
  `data/microtrade-state.json` und überleben einen Neustart; ein gesperrter
  Bestand wird auch danach glattgestellt. Fehlt ein frischer Kurs, bewertet
  der Motor mit dem letzten Bid, nie mit null. Reset nur mit `MIKRO-NEUSTART`.
- **Dienst:** `POST /api/microtrade` mit `start`, `stop`, `kill`, `reset`;
  `GET /api/state` liefert `microtrade` (Konfiguration, Grenzen, Journal,
  Statistik). `stop` stoppt bewusst den ganzen Papier-Loop, damit das Konto
  nicht still an den alten Ticket-Loop zurückfällt. Autostart über
  `app.py --microtrade` oder `[microtrade] autostart = true`.
- **Oberfläche:** Panel **Mikrohandel** in den Kontodetails mit
  Start/Stop, **Notaus** (sperren und glattstellen), **Neu scharf** (nur mit
  `MIKRO-NEUSTART`), realisiertem Netto, Trades, Trefferquote, Tagesergebnis
  gegen Limit und Sperrgrund.
- **CLI:** `tools/microtrade.py --status|--start|--stop|--kill|--reset|--report`.
- **Tests:** `tests/test_microtrade.py` (25 Fälle, inklusive Kausalität,
  Neustart-Persistenz, Glattstellung nach Kill und beiden Gebühren) und
  `tests/test_microtrade_service.py` (4 Fälle über `PaperLive` und die API).
- **Grenze:** Paper-Fills sind gestellte Kurse, kein Queue-Modell. Ein
  positiver Journal-Wert über wenige Trades ist kein Vorteil. Die
  Echtgeld-Schleuse (`live_gate.py`) bleibt zu; Details und die fehlenden
  Nachweise stehen in [MICROTRADE.md](MICROTRADE.md).

## Review 93eb7c7, täglicher Forward-Refresh und laufender Autopilot (22. November 2026, nachmittags)

**Arbeitsbaum:** `main`, kein Push. **657 Tests, 2 übersprungen, OK.** Dienst:
`http://127.0.0.1:8766`, Datenordner `data`, Modus `PAPER_ONLY`. Details:
[REVIEW_AND_RUN_2026-11-22.md](REVIEW_AND_RUN_2026-11-22.md).

- **Konto-Vereinheitlichung repariert:** `/api/live-gate`, `autopilot._paper`
  und `_paper_summary` lesen jetzt `_paper_account_snapshot()` statt des
  eingefrorenen Arbitrage-Ledgers. `autopilot._activate` startet wirklich den
  PaperLive-Motor und meldet dessen `running`-Status. Der tote KI-Routenpfad
  (`account.preference` auf einem nie laufenden Ledger) und der implizite
  Paper-Start über `/api/optimize` sind entfernt. KI-Rat ist Anzeige, kein
  Orderrecht.
- **Paarungs-Gate:** unverändert streng (500 ms, 80 % Abdeckung, kein Fallback
  bei vorhandenen, aber nicht passenden Paar-Metadaten). Zwei neue Tests decken
  genau diese Fälle ab. Der Maker-Report bleibt bei p95 62 ms und
  `same_moment=true`; 0 realistische Kandidaten.
- **Forward-Test:** `forward_refresh.py` läuft als Thread im Dienst und
  aktualisiert den registrierten BTC/ETH/XRP-Test täglich um **00:15 UTC**.
  Zustand: `data/forward-test/refresh-state.json`; Bericht:
  `data/backtests/carry-forward.json`; Abbrüche und Fehler werden geloggt,
  Retry nach 30 Minuten. Nur abgeschlossene UTC-Tage zählen; ein offener
  Tagesbar wird verworfen. Erster Lauf 22.11. 15:58 UTC: `waiting_for_data`,
  0 Trades, `data_fresh=true`, nächster Lauf 23.11. 00:15 UTC. Keine Promotion.
- **Neue Idee, erster Baustein:** `tools/orderbook_capture.py` kann mit
  `--hours` kontinuierlich aufzeichnen und mit `--keep-days` alte Zeilen
  verwerfen (`prune_snapshots`, Test vorhanden). Empfohlen: BTC/ETH/XRP,
  10-s-Intervall, 600-s-Blöcke, 30 Tage. Noch nicht im Dauerbetrieb.
- **Autopilot:** `continuous=true`, `scope=everything`, `all_models=true`,
  gestartet am **22.11.2026 15:58:23 UTC**, Zyklus
  `75e14ce8533a47689259473450597883`. Erster Zyklus läuft; Abschlussstatus,
  Laufzeit, Jobfehler und Modellstatus werden im Review-Dokument nachgetragen.
  **0 Promotion.**

## Funding-Carry, Berichtsnormalisierung und Dashboard-Details (21. November 2026, spät)

**Arbeitsbaum:** `main`, kein Push. Die gespeicherten `latest.json`- und Cycle-Berichte sind jetzt aus der maßgeblichen Job-Datenbank normalisiert: alle Jobs terminal, Kandidaten bleiben historisch, nur echte `strategy_swarm`-Kandidaten werden blockiert. Ein neuer Test prüft alle Jobzustände und eine künftige echte Freigabe.

**Neue Research:** `funding_carry.py` misst delta-neutralen Spot-/Perp-Carry mit Funding, Basisänderung und vier Gebührenbeinen. Lauf über BTC/ETH/SOL/XRP/BNB, 10 bp je Leg und Seite, 14 Tage: **0 Kandidaten**. Der Bruttocarry ist positiv (+0,12 bis +0,39 % je Trade), aber das Kostenbudget liegt nur bei rund 8 bp je Leg und Seite; der Holdout ist in allen fünf Märkten negativ. Keine Promotion, keine Echtgeld-Freigabe. Details: [RESEARCH_NEXT_2026-11-21.md](RESEARCH_NEXT_2026-11-21.md).

**Maker-Fill und Cross-Section (gleicher Lauf):** `maker_fill_report.py` kombiniert 380 lokale Top-of-Book-Snapshots (38 je Markt und Seite, 5 Minuten, 2-s-Intervall) mit dem Funding-Cache. Public (Spot 10 bp + Perp 2 bp, plus Adverse Selection) ergibt **11/3 bp, 0/5 Beine innerhalb von 5 bp, 0 Carry-Kandidaten**. Reduced (2/2 bp, ausdrücklich Annahme) ergibt **3/3 bp, 5/5 innerhalb von 5 bp** und drei Carry-Kandidaten nur unter dieser Gebührenannahme: BTC Holdout +0,0459 %, ETH +0,0222 %, XRP +0,0110 %. **Promotion-Kandidaten: 0.** `funding_cross_section.py` handelt long die niedrigste und short die höchste Funding-Rate, delta-neutral mit Spot-Borrow: **5 Märkte, 53 Trades, Mittel −0,3615 %, Holdout −0,6901 %, 0 Kandidaten**. Die Snapshot-Messung ist eine kurze Live-Stichprobe, kein historischer Fill-Nachweis; ohne bestandenen Holdout und Vorwärtstest bleibt alles gesperrt.

**Dashboard:** Training-Details starten eingeklappt; jedes Panel mit Kopfzeile hat einen persistenten Details-Schalter (Local Storage). Das EUR-Kursband ist statisch und zeigt je Fensterbreite 5–7 Kurse statt einer Marquee-Kopie; die Serienfarben sind Teal, Amber, Blau, Magenta und Olive. Der Chart-X-Bereich startet bei der ersten Messung, statt eine leere 5-Minuten-Fläche zu zeigen, bricht bei Datenlücken ab und das Paar-Auswahlfeld enthält nur 30 Paare mit mindestens zwei Börsen. Sichtprüfung bei 1440×900 und 1280×800: kein Seitenüberlauf, kein interner Rail-Scroll, Schalter sichtbar. Keine neue Orderfunktion.

**Validierung:** Gesamtsuite **633 Tests, 2 übersprungen, OK**; `node --check` für `app.js` und `workbench.js` OK. `tools/research_gates.py` endet mit `Status: ok` über 56 Märkte; `funding_carry_candidates=0`, `funding_cross_candidate=false`, `maker_legs_within_5bp=false`. `tools/full_review.py` meldet keine fehlenden Berichte.

## Neue Gates: Borrow, Auktion, Options, Ton, Qualität (21. November 2026, spät)

**Arbeitsbaum:** `main`, kein Push. Gesamtsuite: **603 Tests, 2 übersprungen, OK**. Dienst: `http://127.0.0.1:8766`, Datenordner `data`, Modus unverändert `PAPER_ONLY`. Der begrenzte `core`-Autopilot lief mit **8/8 Jobs, 0 Fehlern**; der vollständige `everything`-Lauf mit `all_models=true` endete am **21.11.2026 um 22:50 mit READY (12/12 Jobs, 0 Fehler)**. Details im Abschnitt „Autopilot full“.

### Was neu gebaut und gemessen ist

- **Borrow-/Short-Carry für Pairs** (`pairs_backtest.py`): 100 bp p. a. auf dem Short-Leg-Marktwert, ohne Rebate, je Haltedauer; vier Legs à 20 bp bleiben separat. Aggregate `borrow_pct_total`, `borrow_pct_mean`, `avg_short_notional_pct`. Neuer Lauf: **64 Kandidaten, 41 mit Trades, 0 bestanden**; BZ/GC +19,26 % mit nur 4 Trades, MA/MSFT +3,72 % mit 16 Trades. Borrow allein ist klein, aber die Gate-Kriterien bleiben hart. Keine Promotion.
- **Auktions-/Overnight-Reversal** (`overnight_reversal.py`): Signal strikt vom Vortag, Entry im heutigen Close, Exit im nächsten Open; echte Auktionsprints nur aus `data/global/auctions.json`. **40.380 Proxy-Trades, 0 Auktionsfills, Mittel −0,3762 %, Treffer 27,52 %, Status `proxy_only`**. Ohne lizenzierte Auktionsdaten kann der Lauf niemals bestehen; das negative Ergebnis ist trotzdem dokumentiert, nicht als allgemeine Overnight-Widerlegung verkauft.
- **Options-implied Skew/VRP** (`options_vrp.py`): strikter Parser für 25-Delta-Skew, Forward-Return und `available_at`; ohne `data/global/options.json` **`insufficient_data`**. Keine Black-Scholes-Erfindung.
- **Earnings-Call-Ton/Guide** (`earnings_tone.py`): Lexikon-Ton plus Guidance, Handel erst nach `available_at`; ohne `data/global/transcripts.json` **`insufficient_data`**. Kein Ersatz durch 8-K-Überraschung.
- **Accruals/Qualität** (`quality_factor.py`): SEC-Companyfacts, Filed/Period-End getrennt, monatlicher Long/Short mit Kosten. **230 Jahresfilings, 17/19 US-Titel, 120 Monate, Mittel −2,2761 %, kumuliert −95,912 %, P 0,0045; Holdout 48 Monate −2,079 %/Monat; `candidate=false`.** TSM/XOM fehlen weiter.

### Robustheit und gefundene Fehler

- **PEAD nach Cache-Reparatur:** 201 Tagescluster, +2,2981 %, P 0,9845 (Block 10 0,9625); 10/15 positiver Holdout, 0 FDR; je Symbol nicht überlappend +1,4488 %, global **−0,1691 %**; Placebo-p **0,381238**. `exploratory_candidate=true`, `candidate=false`.
- **Risk-Rotation neu:** 152 Perioden, 9,114 Jahre, Ø-Exposure 52,3 %, 4 Stopps; 20 bp +225,86 %, DD **24,59 %**, aber **−2.609,76 pp** gegen Gleichgewichtung; Holdout +8,82 %. `changes_failed_verdict=false`.
- **Deflated Sharpe:** 164 Trials, Rotation **0,351**, PEAD **0,318**. Diagnose, keine Promotion.
- **Versteckter Cache-Fehler behoben:** `WorldMarkets.refresh()` löschte jede fremde JSON-Datei unter `data/global/`; damit verschwanden SEC-Earnings, Fundamentals und ECB-Cache und PEAD war zeitweise leer. Jetzt werden nur echte Marktcaches mit `symbol`/`fetched_at`/`bars` entfernt; `test_refresh_does_not_delete_shared_research_caches` schützt die Quellen. Nach dem Fix Earnings/Fundamentals neu geladen und PEAD wiederholt.
- **Autopilot-Bericht:** Nach `READY` zeigte `latest.json` noch `report RUNNING / cleanup QUEUED`. Der Abschlussbericht patcht jetzt nach erfolgreicher Bereinigung die terminalen Jobzustände. Im vollständigen Lauf blieb zusätzlich `report` als `RUNNING` stehen, weil die Bereinigung in der `everything`-Reihenfolge **vor** dem Bericht läuft und der Bericht seinen eigenen DB-Zustand erst nach dem Schreiben erhält. `_report()` setzt den Berichtsjob im Snapshot nun ausdrücklich auf `COMPLETED`; `test_final_report_does_not_leave_report_or_cleanup_running` prüft das. Der gespeicherte Abschlussbericht wurde zusätzlich nachträglich auf **12/12 COMPLETED** normalisiert.
- **Irreführender Schwarm-Status behoben:** Ein Holdout-Sieger (BREVEUR) wurde als `qualified=true` an API/UI geliefert, obwohl keine Promotion erlaubt ist. Jetzt: `qualified=false`, `holdout_passed=true`, `approved/live_ready/promotion_allowed=false`, `status=not_approved`; `summary.champions=0`, `summary.candidates=4` (BREVEUR, TWTEUR und zwei weitere Holdout-Kandidaten). Legacy-`champions.json` wird beim Lesen normalisiert. UI: „Bester Research-Kandidat · nicht freigegeben“; Bericht: `approval_status=not_approved`. Tests in `test_champions.py`.
- **Warteschlangen-Nebenwirkung behoben:** Ein bloßes Öffnen von `JobQueue` (z. B. durch einen Statusleser) führte bei einer älteren Datenbank zur Wiederaufnahme des laufenden Jobs. `recover=True` ist jetzt nur noch der explizite Startpfad des Autopiloten; Beobachter öffnen ohne Recovery. Regressionstest `test_opening_queue_without_recovery_never_requeues_a_live_job`. Der laufende Trainingsprozess blieb aktiv; sein DB-Status wurde nach der Beobachtung wieder auf `RUNNING` gesetzt.
- **Cache-Frische zentral:** `cache_freshness.py` prüft Quelle + `fetched_at`, nicht Mtime. SEC-Earnings 7 d, Fundamentals 30 d, ECB 12 h, lizenzierte Eingaben 30 d. Stale Daten bleiben Research-Historie, setzen aber `data_fresh=false` und blockieren den Kandidaten. ECB-Refresh ignoriert eine bloß berührte Datei. Tests in `test_cache_freshness.py`.
- **Borrow-Sensitivität:** Pairs mit 0/100/300 bp p. a. auf dem Short-Leg: jeweils 64 Kandidaten, 41 mit Trades, **0 bestanden**; Summe der Einzelpaar-Endstände −303,26 / −319,94 / −352,95 pp. Das negative Urteil ist stabil.

### Autopilot full: READY (21.11.2026, 21:30–22:50)

- **Zyklus:** `225d6a3eee9745d9834d6fe9d3b03b1e`, `scope=everything`, `all_models=true`, `continuous=false`, `wait_for_quotes=false`; Laufzeit **80 Minuten**. Alle **12/12 Jobs COMPLETED**, **0 Job-Fehler**. Der Dienst wurde danach neu gestartet, damit API und Bericht den korrigierten Code ausliefern.
- **Training:** `train_core` auf 5 Referenzmärkten; `train` mit `scope=full_history` auf **848 Märkten mit ausreichender Historie** (der Katalog umfasst 1.050 Märkte). Trainiert wurden **LightGBM, PyTorch LSTM, FinRL/PPO und LightGBM-Orderbuch**; **10 verifizierte Ledger-Läufe**, Rohdaten-Löschung bestätigt. Kein Modell qualifiziert (`qualified=false`).
- **Validierung:** 848 Märkte geprüft, **0 walk-forward qualifiziert**. Die Research-Gates liefen mit 0 Fehlern; alle 13 Gate-Bereiche meldeten `ok`, aber die inhaltlichen Urteile bleiben negativ (Rotation, Risk-Rotation, Pairs, PEAD, Quality usw. bestehen nicht).
- **Schwarm:** **555 EUR-Spotmärkte**, **275.667 geprüfte Varianten**, **2.040 Finalisten**, **3 echte Holdout-Prüfungen**, **0 bestanden**. 45 Märkte hatten zu wenig Daten und wurden als `INSUFFICIENT_DATA` übersprungen (kein Absturz). Bester Kandidat: **Bitvavo:KAIAEUR**, Endstand 22,57 € bei 25 € Start, netto **−2,43 €**, `passed_at_25=false`.
- **Papier/Gates:** Eigenkapital **249,46 €**, P&L **−0,54 €**, **0 Trades**, Drawdown 0,14 %, `live_ready=false`, `mechanically_tested=false`. Das 5-Gate-System bleibt gesperrt; keine Promotion, keine Orderfreigabe.
- **KI-Review:** `TUNE_FEATURES` (3 Stimmen), `STOP_STRATEGY` (1), `KEEP_PAPER` (0), `LOWER_RISK` (0); `order_permission=false`. Der Rat empfiehlt Feature-Arbeit, keine Freigabe.
- **Kandidatenstatus:** BREVEUR bleibt **Holdout bestanden, aber nicht freigegeben** (`qualified=false`, `holdout_passed=true`, `approved=false`, `live_ready=false`, `promotion_allowed=false`, `status=not_approved`). `summary.champions=0`, `summary.candidates=4`.
- **Status:** `READY`, `PAPER_ONLY`, keine Promotion.

### Offen

- **Echte Auktionsdaten** fehlen; Overnight bleibt `proxy_only`.
- **Optionsketten und Transkripte** fehlen; beide Gates bleiben `insufficient_data`.
- **Qualität** nur 17 US-Titel, kein breites Punkt-in-Zeit-Universum; Ergebnis negativ.
- **Survivorship, Rohstoff-Curves, FX-Preisreihen** bleiben wie zuvor offen.
- **Kein Echtgeld, kein Push.**

## Alle zwölf Prüfungen: Rotation, PEAD, ECB, Carry, Paare, Kosten, Vorwärtstest (21. November 2026, abends)

**Arbeitsbaum:** `main`, kein Push. Gesamtsuite: **571 Tests, 2 übersprungen, OK**. Dienst: `http://127.0.0.1:8766`, Datenordner `data`, Modus unverändert `PAPER_ONLY`. Vollständiger Bericht: [RESEARCH_2026-11-21.md](RESEARCH_2026-11-21.md).

### Neu gebaut und gemessen

- **Rotation hart geprüft** (`rotation_review.py`): 152 Perioden, 9,109 Jahre. 10 bp +1.640,27 %, DD 74,2 %; 20 bp **−28,81 pp** gegen Gleichgewichtung, 30 bp −64,44 pp; Holdout +6,95 %. Kapazität **629.563 €** bei 1 % ADV, nur Aktien/Krypto/Devisen; Futures/Indizes sind wegen unbekanntem Kontraktmultiplikator ausgeschlossen. **Nicht bestanden.**
- **Survivorship** (`survivorship.py`, `tools/universe_audit.py`): Punkt-in-Zeit-Universum, Delisted-Register und CSV-Import fertig. Beschaffung **gescheitert**: Yahoo 404 für TWTR/ATVI/SIVB/FRC, Stooq-JavaScript-Prüfung. Register 0 Titel, `survivorship_complete=false`. Siehe [UNIVERSE.md](UNIVERSE.md).
- **Commodity-Carry/Term-Structure** (`carry.py`): Roll-Rendite, Curve-State, Kosten und Holdout fertig. Keine Rohstoff-Curves unter `data/global/curves.json` → `insufficient_data`. VIX-Terminstruktur als freie echte Kurve, Signal strikt vom Vortag: **+17,07 %** gegen Passiv **+214,37 %**, DD 28,6 %, Holdout **−0,47 %**. Die frühere gleichtägige Variante (−26,31 %) war ein Lookahead und ist entfernt. Kein Carry-Vorteil.
- **PEAD** (`pead.py`): SEC-**8-K Item 2.02**, 19 US-Titel, Überraschung abnormal bis Filing-Close, Einstieg nächster Open, 60 Bars, 20 bp. 15 auswertbar, 9 mit positivem Holdout-Überschuss, 0 Einzelmarkt-FDR. Gepoolt: 198 Tagescluster, **+2,05 %** Überschuss, P 0,969 (Block 10: 0,947). **Der Placebo-Test entzaubert den Kandidaten; `candidate=false`, `promotion_allowed=false`.**
- **Kosten kalibriert** (`cost_calibration.py`, `tools/cost_report.py`): Binance-EUR-`bookTicker`, 3×8 Snapshot, medianer Krypto-Halbs-Spread **2,68 bp** statt 10 bp. Aktien/Indizes/Rohstoffe/Devisen bleiben statisch. Audit und Weltbericht nutzen die Kalibrierung.
- **Benchmark-Reset** (`benchmark_reset.py`): 84 Monate, Beta 0,341. Passiv +221,58 %, same-beta +51,88 %, vol-matched +62,61 %, Policy +14,31 %. Alle Exzesse negativ; 1-Jahres-Fenster negativ. **Nicht bestanden.**
- **Pairs** (`pairs_backtest.py`): 46 Kandidaten, 32 mit Trades, **0 bestanden**. Bestes HG/PL +14,92 % mit 4 Trades, q 1,00; MA/MSFT 16 Trades, +5,05 %, Treffer 44 %.
- **ECB-FX verdrahtet** (`ecb_fx.py`): ECB primär, strikt vor dem Handelsbar, 5 Tage für TARGET-Feiertage, Yahoo-Fallback 4 Tage. 7.141 Tage je Währung, Referenzkalender sauber. `fx_conversion` nennt je Währung `ecb`/`yahoo`/`peg_ecb`. Die fünf FX-**Preisreihen** bleiben lückenhaft; ECB ist kein OHLC. Siehe [FX_DATA.md](FX_DATA.md).
- **Meta-Labeling ausgeweitet**: Einzelmarkt 5/56 verbessert, 42 ohne genug Labels, Basis 1.523,06 € → Gate 1.292,13 €. Gepoolt 0/6 Familien verbessert. Neue Merkmale und Schwellen-Sweep vorhanden; Gate bleibt Prüfwerkzeug.
- **Lead-Lag** (`leadlag.py`, `tools/leadlag_scan.py`): 38 Tests über Lag 0/1, Gap und Intraday, 60/40-Split, Kosten je Wechsel, BH. **0 bestanden**; beste Intraday-Trefferquote 52,8 %, netto −5,2 bp.
- **News-Gate** (`news_gate.py`): 727 GDELT-Artikel, 5 Märkte mit genug Abdeckung, 51 zu dünn, **0 blockierte Einstiege**. Kein marktspezifisches FinBERT; das Lexikon ist kein Ersatz.
- **Paper-Forward-Test** (`forward_test.py`): vorab registriert am **2026-11-21T16:09:08Z**, 6 Monate, 30 Trades, **0/30** geschlossen. FIFO-P&L, Drawdown-Alarm, CUSUM. `promotion_allowed=false`. Siehe [FORWARD_TEST.md](FORWARD_TEST.md).

### Nachtrag: Robustheit, Risk-Rotation und Ein-Klick-Gates

- **PEAD-Placebo:** 500 Zufallseinstiege je Symbol/Kalenderjahr außerhalb der Ereignisfenster. Beobachtet +1,85 %, Placebo-Mittel +2,49 %, p **0,746**. Der Placebo ist besser; der Überschuss überlebt nicht.
- **PEAD nicht überlappend:** je Symbol 211 Ereignisse, +0,83 % (175 Cluster: +0,73 %, P 0,746), kumuliert −26,18 %; global 38 Ereignisse, +1,44 %, P 0,667, kumuliert +13,56 %. Kein stabiler Effekt. `exploratory_candidate=true`, `candidate=false`.
- **Risk-Managed Rotation** (`rotation_risk.py`, Bericht `rotation-risk.json`): vorab registriert am **2026-11-21T21:15:00Z**, Hash `9933214d…20af0`, kein Parameter-Sweep. 152 Perioden, Ø-Exposure 54,5 %, 3 Cash-Perioden. 20 bp +231,59 %, DD **28,1 %**, aber **−1.400,24 pp** gegen Gleichgewichtung; Holdout +15,13 %. **`passes=false`, `changes_failed_verdict=false`.**
- **Deflated Sharpe** (`deflated_sharpe.py`): 106 Trials gezählt. Rotation Sharpe 2,98 gegen Null-Maximum 3,28 → **0,395**; PEAD 1,91 gegen 2,59 → **0,240**. Beide bleiben unter einer belastbaren Schwelle.
- **Ein-Klick-Autopilot:** Der Übersichtsknopf startet jetzt `scope=everything`; der Zyklus enthält `research_gates` zwischen Validierung und Schwarm. `tools/research_gates.py` lief mit **56 Märkten, Kalibrierung aktiv, 0 Gate-Fehlern**.
- **Datenretention:** `lifecycle.cleanup` behält 100 Autopilot-Zyklen, 2.000 History-Zeilen und 5 Backups; Logs werden rotiert. Kein unbegrenztes Anwachsen der Zyklusberichte.
- **Vereinfachung:** Der Doppel-Import-Hack in `execution_reality.main` ist entfernt; `apply_to_execution(..., reality=...)` übergibt das laufende Modul. `carry.strategy_series` hat keinen ungenutzten Holdout-Parameter mehr.

### Neue Tests und Berichte

- Neue Testdateien: `test_ecb_fx`, `test_survivorship`, `test_carry`, `test_cost_calibration`, `test_benchmark_reset`, `test_rotation_review`, `test_rotation_risk`, `test_deflated_sharpe`, `test_pairs_backtest`, `test_pead`, `test_meta_labeling_pooled`, `test_leadlag`, `test_news_gate`, `test_forward_test`. Suite: **571 Tests, 2 übersprungen, OK**.
- Neue Berichte: `execution-reality.json`, `rotation-review.json`, `benchmark-reset.json`, `pairs-review.json`, `carry-review.json`, `pead-review.json`, `meta-label-gate.json`, `meta-pooled.json`, `leadlag-scan.json`, `news-gate.json`, `universe-audit.json`, `cost-report.json`, `research-summary.json`.
- **Weltbericht neu:** 56 Märkte, **0 FDR-qualifiziert, 0 Watchlist**, 5 FX-Kalenderauffälligkeiten; Rotation 111 Perioden **+1.590,68 %**, CAGR 36,40 %, DD 74,3 %. Drei Holdouts (EUR/CHF, Hang Seng, Siemens) **nicht bestanden**.

### Offen und bewusst nicht vorgetäuscht

- **Survivorship:** keine lizenzkonforme Delisting-Quelle; Register leer.
- **Commodity-Carry:** keine Punkt-in-Zeit-Terminkurven; `insufficient_data`.
- **PEAD:** Placebo p 0,75 und nicht überlappende Fenster stützen keinen Vorteil; nur US-Großcaps, 8-K-Item als Proxy.
- **Risk-Rotation:** Drawdown sinkt, aber der vorab registrierte Überschuss gegen Gleichgewichtung ist stark negativ; keine nachträgliche Rettung.
- **Aktien-Spreads:** unkalibriert; nur Krypto ist gemessen.
- **FX-Preisreihen:** 5 Lücken bleiben; ECB behebt die Umrechnung, nicht die Handelbarkeit.
- **Forward-Test:** braucht Kalenderzeit; 0/30 Trades.
- **Echtgeld:** keine Keys, kein belegter Vorteil, `PAPER_ONLY`.

**Fazit:** Die Prüfkette ist breiter und strenger, findet aber weiterhin **keinen kostenbelastbaren Vorteil**. `qualified=[]`, `watchlist=[]`, 5-Gate-Schleuse zu.

## Auswahl/Holdout, Ausführungskosten, Roster und redaktionelle Oberfläche (21. November 2026, nachmittags)

**Arbeitsbaum:** `main`, kein Push. Gesamtsuite: **466 Tests, 2 übersprungen, OK**. Dienst: `http://127.0.0.1:8766`, Datenordner `data`, Modus unverändert `PAPER_ONLY`.

### Auswahl und Holdout sind getrennt

- `tools/global_backtest.py` berechnet `P(Edge)`, `qualified`, `best`, `families` und die Beobachtungsliste **nur aus den ersten N−1 Folds** (Auswahlfenster). Der letzte Fold ist ausschließlich `holdout_check`; er darf keine Familie neu wählen.
- `holdout_candidates` nennt die drei stärksten Auswahlkandidaten, auch wenn sie die Schwelle nicht erreichen. Der Bericht enthält `selection_folds` und `selection_rule`.
- `tests/test_global_backtest_selection.py` beweist die Isolation: Eine drastische Änderung des letzten Folds verändert `qualified`, `best`, `families`, `q` und `watchlist` nicht. Ein zweiter Test liest den letzten Fold separat.
- **`walk_forward.py` Triple-Barrier-Fix:** Der Vergleich nutzte Integer `BUY` gegen String `"BUY"`; Ziel-Treffer wurden dadurch nie gezählt. Jetzt korrekt, Test in `tests/test_walk_forward.py`.
- Neuer Weltbericht: **56 Märkte, 0 FDR-qualifiziert, 0 Watchlist**, drei Holdout-Kandidaten (EUR/CHF P 0,8635, Hang Seng 0,8315, Siemens 0,6335) – **alle nicht bestanden**. Rotation: 111 Perioden à 21 Tage, +1.842,08 %, CAGR 38,49 %, DD 74,3 %.

### Ausführung, Kosten und Prüfschichten

- **`execution_reality.py`:** kausale EUR-Umrechnung mit Vortagesschluss (HKD/DKK-Pegs erlaubt), Spread und Impact je Anlageklasse, Handelskalender, Dividenden-/Survivorship-Flags. 56 Märkte, **5 FX-Datenlücken (5–8 Tage)** bleiben als Kalenderauffälligkeiten sichtbar, höchste Rundlaufkosten **106 bp** (Silber, Platin, Kupfer). FX und Krypto dürfen Wochenendbars haben; Aktien nicht. FX-Kurse älter als vier Tage werden verworfen; betroffene Märkte sind `data_quality=gap` und können nicht qualifizieren. Die ECB-Alternative ist in [`docs/FX_DATA.md`](FX_DATA.md) dokumentiert, aber noch nicht verdrahtet.
- **`meta_labeling.py`:** Triple-Barrier-Labels und logistisches Gate mit Walk-Forward-Trainingsfenster. **5 von 56 Familien verbessert, 40 ohne genug Labels**; Summe Basis 1.662,40 € gegen Gate 1.382,21 €. Das Gate bleibt Prüfwerkzeug, keine Freigabe.
- **`tools/session_leadlag.py`:** 19 Märkte. Der Gap ist je nach Markt **44,8–72,1 %** treffsicher; der handelbare Open-to-Close-Teil nach Kosten erreicht **46,8–54,6 %**, **0 bestanden**. Eine ML-pro-Markt-Behauptung wird daraus nicht abgeleitet.
- **`tools/regime_overlay.py`:** Volatilitätsziel 10 % (realisiert 5,94 % → Exposition 1,0), DD-Stopp, Half-Kelly. Basis 14,31 % / DD 10,7 %; Overlay 14,19 % / DD 10,7 %; Kelly 7,30 % / DD 5,5 %. Sensitivität 6 % → 7,67 % / DD 10,7 %, 4 % → −2,58 % / DD 9,7 %: **kein Drawdown-Vorteil** des Vol-Ziels.
- **`explain.py`** erklärt je Markt und Familie den letzten Entscheid (Warmup, kein Signal, Abwesenheit eines bestätigten Trends, Kosten über 300-bp-Ziel, Meta-Gate) und liefert immer `orders=0`. **`tools/monthly_report.py`** schreibt `data/reports/monthly-YYYY-MM.md` aus den vorhandenen Berichten, inklusive „Warum kein Trade“ und Grenzen.

### Roster und Oberfläche

- **`bot_sizing.py`:** `load_sizing()` liest live `data/models/bot_roster.json`, sonst `data/backtests/anchored-latest.json`, sonst die committed Momentaufnahme `docs/bot_roster_snapshot.json`. Die Karte meldet `source` (`local_report`, `recomputed`, `committed_snapshot`) und zeigt je Sleeve den **Prüfpfad** (`review_models`) sowie „Modell nur Prüfung, kein Orderrecht“. Kein Sleeve hat eine ungenutzte Zuordnung.
- **FreeLLMAPI:** Profil `FreeLLMAPI (lokal)`, `http://127.0.0.1:31415/v1`, Modell `auto`, Token per DPAPI gespeichert, Rolle `analyst`. `/v1/models` und Chat-Completion antworten HTTP 200.
- **Redesign:** `static/theme.css` nutzt Papierpalette (`#f8f5ee`), Serifenziffern, Haarlinien und keine Karten/Pills. Geprüft bei 1440 × 900 (Seitenscroll 0, Rail 732/732, Weltmärkte enden bei 888 px) und 1280 × 800 (Scroll 0, Rail 632/632, Ende 788 px). Training-View zeigt die Sizing-Karte mit beiden Prüfpfaden; die 512-px-Screenshots sind ein Aufnahmefehler der Vorschau, die DOM-Messwerte sind maßgeblich.

### Agent-Skills und Prüfpfad

- **28 externe Quant-Skills** liegen unter `.agents/skills`: 21 aus `ml4t/skills` (Apache-2.0, inklusive der fünf Abhängigkeiten) und 7 aus `Kryhr/26-quant-trading-skills` (MIT). `ml4t-kill-switch` wurde entfernt, weil er auf Live-Broker und `close_all_positions` ausgelegt ist. Quellen, Lizenzen und Reihenfolge stehen in `.agents/skills/README.md`.
- **`spreadwerk-paper-research`** ist der lokale Einstieg: Kausalität → Universum/Kalender → Kosten → Validierung → Authentizität → Modellfilter → Risiko → Vorwärtstest → Reproduzierbarkeit. `AGENTS.md` verweist darauf. Zwei Fremd-Skills wurden für die Projektregeln angepasst: `ml4t-calendar-ops` verbietet Preis-Forward-Fill, `paper-trading-and-forward-test-protocol` schreibt das interne Ledger statt einer Broker-Sandbox vor.
- **`tests/test_strategy_lookahead.py`** prüft alle Strategiefamilien mit zwei Verfahren: Abschneiden der Zukunft und Korrumpieren aller Zukunftsbarren. Beide dürfen keinen Signalwert vor dem Schnitt verändern.
- **FX-Kalender:** Wochenendbars sind bei FX erlaubt, 5–8-Tage-Lücken aber nicht. Der Bericht weist deshalb wieder **5 Auffälligkeiten** aus; die vorherige 0 war eine zu großzügige Lücke.

### Offen und bewusst nicht vorgetäuscht

- **Survivorship-freies Universum:** keine delisteten Titel oder lizenzkonforme Quelle; der Long-Bias bleibt ausgewiesen.
- **6–12-Monats-Papier-Vorwärtstest:** braucht Kalenderzeit; der laufende Dienst ersetzt ihn nicht.
- **News/FinBERT pro Markt:** keine marktspezifischen Labels, nur BTC und Schlagzeilen.
- **5-Gate-Neuschnitt:** kein Kandidat; eine Lockerung ohne Evidenz wäre schädlich, die Schleuse bleibt zu.
- **Echtgeld:** keine Exchange-Keys, kein nachgewiesener Vorteil, `PAPER_ONLY`.

**Fazit:** Die Prüfkette ist strenger und reproduzierbarer geworden, aber sie findet weiterhin **keinen kostenbelastbaren Vorteil**. Der ehrliche Zustand ist „nicht freigegeben“, nicht „profitabel“.

## Lesbares News-Band, ein Bildschirm und der ehrliche 10-Jahres-Test (21. November 2026)

**Arbeitsbaum:** `main`, kein Push. Gesamtsuite: **421 Tests, 2 übersprungen, OK**. Dienst: `http://127.0.0.1:8766`, Datenordner `data`, Modus unverändert `PAPER_ONLY`.

### Oberfläche

- **News-Band:** zwei vollständige Schlagzeilen statisch statt zehn abgeschnittener Marquee-Einträge; 24 echte Meldungen aus 14 RSS-Quellen bleiben im Modell, KI-Bulletins sind weiterhin ausgeschlossen.
- **1440 × 900:** Seitenscroll 0, Rail 732/732, Weltmärkte enden bei 888 px, KPI 65 px, zwei News-Einträge, Konsole leer.
- **1280 × 800:** Seitenscroll 0, Rail 632/632, Weltmärkte enden bei 788 px, KPI 48 px, zwei News-Einträge, Konsole leer.
- **Stablecoin-Aktion:** Der Knopf wanderte aus dem Kapitalstreifen in die einzeilige Statusleiste (20 px hoch). Dadurch bleibt der Kapitalstreifen bei 81 px und die Weltmärkte passen auch mit sichtbarem Knopf. Footer ist im Dashboard aus; `flex: 0 0 auto` verhindert KPI-Schrumpfung. Die schwarze Canvas-Fläche im Screenshot ist transparente Canvas-Komposition, kein UI-Fehler (20.803 helle Pixel gemessen).

### Papierkonto

- Der KPI kommt jetzt aus dem **Tick-Konto** (`paper_live`, 98,2 €); das Arbitrage-Konto bleibt als „Zweitkonto Arbitrage“ sichtbar (249,2 €). Die frühere Verwechslung 98 €/249 € ist damit erklärt, nicht versteckt. **Seit 22.11.2026** ist das Arbitrage-Ledger nur noch ein schreibgeschützter Scanner und wird nicht mehr als Konto angezeigt; sichtbar ist allein PaperLive.
- **`close_cash_like`:** 7 geerbte Stablecoins verkauft, 5 ohne frischen Quote übersprungen. Cash 0,21 → 14,22 €, danach eröffnete der Tick-Bot 14 neue Positionen (62 → 76), Cash wieder 0,22 €. `funding_rows=1`, Startkapital 99,5323 € unverändert; Einzahlungs- und Handelshistorie bleiben getrennt.
- Der Button „Geerbte Stablecoins schließen“ bleibt sichtbar, solange `cash_like_count > 0`; ein zweiter Lauf überspringt Positionen ohne frischen Quote statt sie zu schätzen.

### Anchored 10-Jahres-Walk-Forward

`tools/anchored_walk_forward.py`: 260 Bars Warmup, 504 Bars Training, monatlich höchster 252-Tage-Sharpe bei positivem 504-Tage-Ergebnis und ≥3 Entries, sonst Cash; 30 bp Wechselkosten, 15 bp Cash-Exit. 56 Märkte, 84 Monate außerhalb der Auswahl (2019-12 … 2026-11):

- **Portfolio +15,02 %**, CAGR **2,02 %**, DD **10,6 %**, P(positiv) 0,874, **P(Edge) 0,0**.
- **Passiv +224,64 %**, CAGR **18,32 %**, DD 17,3 % – die Auswahl verliert deutlich gegen einfaches Halten.
- Beobachtungsliste: LVMH +38,58 % gegen Passiv +8,43 % (P 0,56); XRP −76,99 %; Novo Nordisk −51,06 %; **alle `passed=false`**.
- Feste Familien als Benchmark: `supertrend` **+88,94 %** (CAGR 9,52 %, DD 10,96 %, P 0,998), `momentum` +85,15 %, `bollinger` +38,35 %. Das sind In-Sample-Beschreibungen, kein Vorteilsnachweis.
- **Zuletzt schwächer:** Supertrend +31,37 % seit 2024, +11,27 % 2025, +1,99 % 2026; Bollinger −3,22 % 2026. Ein 50/50-Blend aus beiden: +23,51 % seit 2024, +9,47 % 2025, −0,61 % 2026. Die anchored Auswahl selbst: +0,57 % seit 2024, −4,57 % 2025, −7,31 % 2026. Passiv: +65,33 % / +24,10 % / +2,29 % in denselben Fenstern.

### Optimale Bot-Menge

`bot_sizing.py` und `data/models/bot_roster.json`: aus 10 positiven Familien bleiben nach Korrelations- und Marginal-Sharpe-Prüfung (Schwelle 0,03) **2 Sleeves**: `supertrend` (Sharpe 1,13, CAGR 9,52 %, DD 10,96 %) und `bollinger` (0,82, 4,75 %, 10,37 %). Ø-Korrelation **0,5772**, effektive Breite **1,614**. Bei 100 € Budget: je 40 € pro Sleeve, 20 € Reserve. Das Sizing ist im Dashboard sichtbar und in `model_services` verdrahtet; es ist eine **In-Sample-Zuteilung**, keine Prognose. Jede der zehn Familien trägt im Roster einen **KI-Prüfpfad** (LightGBM, LSTM, PPO für Trend; LightGBM, LSTM, FinBERT für Reversion). Der Modus ist bewusst `advisory_only`: Die Modelle sind auf BTC/EUR und Schlagzeilen trainiert, nicht pro Weltmarkt, und haben kein Orderrecht. Die Karte zeigt diese Grenze an.

### Commit `c2b2987` mit frischem Blick

- **Weltmarkt-Cache:** von 8 auf 10 Jahre / 2.700 Bars erweitert; der alte Bericht war nur deshalb kürzer. Toter `_changed`-Pfad entfernt.
- **Nachrichtenfilter:** nur echte RSS-Quellen; KI-Bulletins bleiben draußen. Keine Änderung nötig, aber verifiziert.
- **Dashboard-JS:** `headlineBook()` nutzt jetzt das Tick-Konto, `renderNews()` zwei Headlines, `body.dash-active` steuert das Ein-Bildschirm-Raster. Beide Dateien bestehen `node --check`.
- **Backtest-Tool:** Rotation kauft/verkauft jetzt am **nächsten Open** statt am Signal-Close (Lookahead entfernt); Auswahl nutzt nur die ersten Folds, der letzte Fold bleibt unberührt. Die 21-Tage-Rotation heißt nicht mehr „Monat“; die CAGR rechnet auf der echten Zeitspanne (109 Perioden, 9,109 Jahre, +2.225,8 %, CAGR 41,26 %, DD 71,1 %). Unbenutztes `math` entfernt.
- **Verifikation:** `python -m unittest discover -s tests` → 421 Tests, 2 übersprungen, OK; `tools/global_backtest.py --offline` → 56 Märkte, 0 FDR-qualifiziert, 2 Beobachtungen, Holdouts nicht bestanden.

**Fazit:** Kein kostenbelastbarer Vorteil nachgewiesen. Absolute positive Pfade existieren (Supertrend), schlagen aber Passiv nicht und verlieren 2026 an Kraft. Echtgeld bleibt gesperrt.

## Weltmärkte, neue Strategien und ein ehrlicher Profitabilitätstest (20. November 2026, spät)

**Arbeitsbaum:** `main`, kein Push. Gesamtsuite: **406 Tests, 2 übersprungen, OK**.
Dienst: `http://127.0.0.1:8766`, Datenordner `data`, Modus unverändert `PAPER_ONLY`.

### Was neu gebaut ist

- **`global_markets.py` – 56 Instrumente aus aller Welt.** US-Megacaps (NVIDIA, Apple, Microsoft, Alphabet, Amazon, Meta, Tesla, AMD, Broadcom, TSMC, JPMorgan, Exxon, Lilly, Visa, Mastercard, Walmart, Costco, Netflix, Oracle), europäische Werte (SAP, Siemens, Allianz, ASML, LVMH, Nestlé, Novartis, Novo Nordisk, AstraZeneca, Shell), Indizes (S&P 500, Nasdaq 100, Dow, DAX, Euro Stoxx 50, FTSE 100, CAC 40, Nikkei 225, Hang Seng), Rohstoffe (Gold, Silber, Platin, WTI, Brent, Erdgas, Kupfer, Mais, Weizen), Devisen (EUR/USD, EUR/JPY, EUR/GBP, EUR/CHF, EUR/CNY) und Krypto-Referenzen in USD. Quelle: öffentliche Yahoo-Finance-Tagescharts, ohne Schlüssel.
- **Bounded Cache.** Ein kompakter JSON-Bestand je Instrument unter `data/global/` (maximal 2.100 Tageskerzen, acht Jahre, split-/dividendenbereinigt über `adjclose`). 56 Dateien, **10 MB**, TTL 6 h, Hintergrundaktualisierung alle 30 min, verwaiste Dateien werden gelöscht. Kein Roharchiv, keine Bilder, keine Duplikate.
- **Drei neue, kausale Strategiefamilien** in `strategies.py`: `supertrend` (ATR-Kanal 14/3), `dual_momentum` (50/200-Trend plus 90-Tage-Momentum), `squeeze_breakout` (Ausbruch aus dem unteren 30-%-Bollinger-Bandbreiten-Quantil). Alle Signale nutzen nur Bars `<= i` und werden am nächsten Open ausgeführt.
- **`probability.py` – Wahrscheinlichkeitsrechnung statt Bauchgefühl.** Brier-Score, Log-Loss, Reliability-Bins, Expected Calibration Error, Temperatur-Kalibrierung, Moving-Block-Bootstrap, gepaarte Edge-Wahrscheinlichkeit, Erwartungswert, gedeckelte Kelly-Fraktion und **Benjamini-Hochberg-FDR-Korrektur** für viele gleichzeitige Strategietests.
- **`tools/global_backtest.py`** – vollständiger Weltmarkt-Backtest mit identischen Kosten (10 bp Gebühr, 5 bp Slippage, doppelte Kosten je Stress-Fold), Bootstrap-Wahrscheinlichkeit, FDR-Korrektur, unberührtem 25-%-Holdout und einer **Cross-Asset-Rotationsstrategie** (Top 5 nach 120-Tage-Momentum, monatliche Umschichtung, Gebühr je Umschichtung).
- **API:** `GET /api/global`, `POST /api/global {"action":"refresh"}`, `GET /api/news`. Das Dashboard enthält `world` (kompakt, ohne die 60-Zeilen-Vollliste) und `news` (24 echte Schlagzeilen mit Quelle, Zeit, Stimmung).
- **Oberfläche:** neues `static/theme.css` – helles, ruhiges Graphit-/Weiß-Design ohne Neon, ein Bildschirm ohne Seitenscrollen ab 1180 px, kompakte KPI-Leiste, Chart und Börsen rechts, Weltmarkt-Rail mit 14 Instrumenten, Live-Finanznews-Band unter dem Kursband. Alle bisherigen IDs und Funktionen bleiben erhalten.
- **Nachrichten-Integrität:** Drei echte Feeds ergänzt (Rohstoffe, NVIDIA & Chips, DAX & Europa), insgesamt **14 echte RSS-Quellen**. KI-generierte „Bulletins" der Anbieter werden **nicht** mehr in den FinBERT-Nachrichtenarchiv- und Label-Pfad gemischt und erscheinen nicht im News-Band. Sie waren zuvor als Schlagzeilen sichtbar und hätten die Stimmungstrainingsdaten verfälscht.

### Gemessene Weltmarkt-Backtests (echte Daten, 20.11.2026)

Lauf: `python -X utf8 tools/global_backtest.py --refresh --folds 3 --min-bars 500`, **56 Märkte**, 672 Familienauswertungen (12 Familien je Markt), Laufzeit 62 s (Daten) bzw. 74 s (Auswertung):

- **0 Märkte nach FDR qualifiziert.** Rohe Testsieger: LVMH (`momentum`, 3/3 Folden positiv und 3/3 über Passiv, 26,25 % Medianrendite, 21,4 % DD, P(Edge) 0,98, q 0,63), XRP (`bollinger`, P 0,98, aber 74,4 % DD) und Novo Nordisk (`macd`, P 0,97, q 0,63). Nach Benjamini-Hochberg (56 Tests, α = 0,10) ist **keiner** signifikant.
- **Unberührtes Holdout (letzte 25 %, nie zur Auswahl benutzt):**
  - LVMH: `bollinger` **16,25 € gegen Passiv 17,66 €**, DD 38,0 %, P(Edge) 0,3145 → **nicht bestanden**.
  - XRP: `rsi_trend` 12,08 € gegen Passiv 10,90 €, DD 60,9 %, P 0,442 → **nicht bestanden**.
  - Novo Nordisk: `mean_reversion` 14,34 € gegen Passiv 9,55 €, DD 44,4 %, P 0,657 → **nicht bestanden**.
- **Rotation:** 74 Monate, **+215,42 %**, CAGR **+20,48 %**, maximaler Drawdown **64,1 %**, Bootstrap-P(positiv) **0,9395**. Die Rendite ist real gerechnet, aber der Drawdown ist für Echtgeld nicht vertretbar; die Strategie ist deshalb **kein Freigabekandidat**.
- **Gold und NVIDIA** sind eingebunden und wurden mit allen Familien geprüft: Gold `momentum` 3/3 Folden, 15,92 % Medianrendite, 22,5 % DD, P(Edge) 0,35; NVIDIA erreichte keine positive Kante. Ein schöner Einzelmarktbefund ist kein Systemvorteil.

**Fazit:** Profitabilität nach Kosten ist **nicht** nachgewiesen. Der Modus bleibt `PAPER_ONLY`; die 5-Gate-Schleuse bleibt zu. Die drei Scheinsieger scheitern genau an der Prüfung, die man für Echtgeld braucht.

### Betrieb und Aufräumen

- Dienst neu gestartet (Port `8766`, Datenordner `data`), Papier-Ticks und Arbitrage-Papierkonto aktiv. Papierkonto unverändert: 99,5323 € eingezahlt, Cash 0,26 €, 60 Positionen, Equity ≈ 98,43 €. Neue Käufe bleiben durch das Exposure-Limit blockiert, bis Positionen schließen.
- `data/global` 10 MB, `data/backtests` 384 KB (eine `world-latest.json` plus höchstens drei datierte Snapshots). Keine Roharchive, kein Trainingsmüll.
- Das Native-Desktop-Fenster wurde für den Neustart beendet; `Spreadwerk.cmd` erkennt den Dienst über `/api/health`.

### Nächste belastbare Schritte

1. **Anchored Walk-Forward über 10 Jahre** mit monatlicher Wiederanpassung und Handelsfenster außerhalb der Auswahl; erst danach über Echtgeld sprechen.
2. **Ausführungsschicht für Weltmärkte** (echte Börsenkurse, FX-Umrechnung, Handelszeiten, Dividenden) – der Backtest rechnet in Landeswährung.
3. **Risikomaß für die Rotation** (Volatilitätsziel, Trendfilter, Drawdown-Stopp) und erneute Holdout-Prüfung, bevor der 64-%-Drawdown akzeptabel wird.
4. **Qwen** ist bewusst nicht eingebunden (Ollama läuft nicht, Training auf Colab). Die Suite meldet den Schritt ehrlich als nicht verfügbar, statt ihn zu erfinden.

## Autonomer Lauf: Suite, Schwarm, Stablecoin-Sperre (20. November 2026, nachts)

**Arbeitsbaum:** `main`, kein Push. Gesamtsuite danach grün (393 Tests, 2 übersprungen).

### Gemessene Trainings-Suite über die echte API

`POST /api/training/suite {"action":"start","scope":"core","max_markets":5}` lief als `complete` in **224,39 s** (7 Schritte, Port `8766`, Datenordner `data`):

- **FinBERT** `trained`: Holdout **40 %**, Basis **40 %**, Mehrheitsklasse **4 %**, 164/48 Labels — `beats_baselines=false`, das fine-tunete Modell wird weiterhin nicht als besser ausgewiesen.
- **LightGBM / LSTM / PPO** `trained`, **Orderbuch** `trained` mit `qualified=false`.
- **Qwen** `probe_failed`: Kalibrator **0,4062** bei 386 Beispielen, Abschlussprobe ohne gültiges JSON. Die Adaption bleibt eine Prompt-/Few-Shot-Anpassung.
- **KI-Trainer** (NVIDIA NIM Lightning): **`TUNE_FEATURES`**.
- **LightGBM-Walk-Forward, 5 Kernmärkte, 0 qualifiziert.** Endwerte Basis: XRPEUR 24,87 € (Drawdown-Sperre), SOLEUR 25,03 €, ETHEUR/LINKEUR/BTCEUR je 25,00 €. Entscheidend: **0–2 vollständige Umläufe** je Markt — der Vorsprung gegenüber Passiv (18,25–22,15 €) entsteht durch **Cash-Halten in einem fallenden Fenster**, nicht durch Handelsvorteil. Ein positiver Abstand zu Passiv ist hier kein Alpha-Beleg.

### Strategie-Schwarm (Bots ausschwärmen)

`POST /api/swarm {"action":"start","candidate_budget":20000,"symbols":["BTCEUR","ETHEUR","SOLEUR"]}` → `run_id 5ab876edb7b648a7aa387f6b6a423b62`, `COMPLETE` in 3,5 min: **12 Märkte**, 33.062 Tageskerzen, **20.000 Varianten geprüft**, 72 Finalisten, 12 Holdout-Auswertungen, **0 bestanden bei 25 €**. Bester Kandidat `Bitstamp:BTCEUR` (`momentum`, entry 160 bp / exit 120 bp, 3/39): 30,20 € Basis, 29,67 € Stress, **+5,71 € über Passiv**, **−1,40 € gegen 20/80-Trend**, 12,31 % Drawdown, 3 Umläufe, `passed_at_25=false`. Ergebnis deckt sich mit dem breiten Lauf: kein Kandidat für die Vorwärtsschicht.

### Behobene Fehler

- **`FAILED` ohne laufenden Job.** `JobQueue.cycle_state()` stufte einen vom Nutzer gestoppten Zyklus als `FAILED` ein, weil `CANCELLED` mitgezählt wurde. Jetzt: `FAILED` nur bei einem echt fehlgeschlagenen Job, sonst `STOPPED`; `snapshot()` meldet den aus den Jobs abgeleiteten Zustand auch im `cycle`-Objekt. Vorher `state FAILED` / `cycle FAILED`, nachher **`STOPPED` / `STOPPED`** bei identischem Datenbestand. Tests: `tests/test_jobs.py` (gestoppter Zyklus, Fehler schlägt Stopp).
- **Papier-Bot kaufte Stablecoins.** `LiveMultiQuote.tick()` eröffnete Tickets in jedem beobachteten Markt, auch in `USDT`, `USDC`, `DAI`, `RLUSD`, `USDE`, `EURCV` — ein Umlauf in einem gepggten Token kann den Take-Profit nie erreichen, kostet 10 bp Gebühr, belegt einen Positionsplatz und läuft in einen veralteten Kurs. Neu: `is_cash_like()` filtert Käufe (Verkäufe bleiben erlaubt), `universe.STABLES` enthält jetzt auch `EURCV`. Test: `tests/test_multi_quote_live.py`.

### Aufgeräumt und Betrieb

- Entfernt: `data/train-api-check`, `data/train-check-20261120`, alle `__pycache__`-Ordner außerhalb der venvs, 0-Byte-Logs (`desktop.err.log`, `desktop.out.log`, `models/shadow.log`). `data` 473 → 472 MB. `data/models/finbert-local` (419 MB) bleibt als trainiertes Modell erhalten.
- `data/.research-staging/research.lock` **nicht** gelöscht: die laufende Suite hielt ihn, der Löschversuch scheiterte erwartungsgemäß. Die Sperre ist kein Datenmüll.
- Dienst neu gestartet (Port `8766`, Datenordner `data`, headless `app.py`), `/api/health` → `PAPER_ONLY`. Papier-Ticks per `POST /api/paper-live {"action":"start"}` gestartet: 60 Positionen, Equity ≈ 98,37 €, Ticks im 20-s-Rhythmus. Fünf geerbte Stablecoin-Positionen bleiben im Bestand; **neue** Käufe sind gesperrt.

### Was weiterhin nicht belegt ist

Profitabilität nach Kosten auf neuen Daten ist **nicht** nachgewiesen. Suite, Schwarm und Walk-Forward finden in diesem Lauf keinen Kandidaten für die Vorwärtsschicht; der Modus bleibt `PAPER_ONLY`. Das nächste billige Experiment bleibt der 30-Tage-Shadow-Replay mit echten Börsenquotes, identischen Kosten und mindestens 30 Trades je Politik gegen Cash und Passiv.

## Autonome Stabilisierung: Papierbudget, Trainingsknopf, Entscheidungsschicht (20. November 2026, abends)

**Commits auf `main`:** `75152c2` (Papierbudget, Entscheidungsschicht, Suite-Status, Nachrichten, Governance), `d21ecf1` (Handoff), `9b929eb` (Sperrdatei nach Stopp freigeben), `22293dd` (API-Prüfung im Handoff), `fa9a497` (Neustartzahl korrigiert) und dieser Dokumentations-Nachtrag. Kein Push, kein neuer Branch, kein Worktree.

### Was nachweislich funktioniert

- **Papierbudget an der Quelle getrennt.** `paper_live.snapshot()` liefert jetzt `configured_capital_eur`, `start_capital_eur`, `start_capital_source`, `cash_eur`, `reserved_cash_eur`, `positions_eur`, `unpriced_cost_eur`, `equity_eur`, `equity_priced_eur`, `capital_mismatch_eur`, `unpriced_count` und `valuation_complete`. Die Oberfläche zeigt sie in `#paper-capital-strip` (Startkapital konfiguriert / Startkapital Konto / Cash / Reserviert / Positionen / Equity).
- **Der gemeldete Widerspruch ist erklärt, nicht weggebucht.** Live-Konto (`data/paper-multi-live.db`): konfiguriert **250,00 €**, tatsächlich eingezahlt **99,5323 €** (aus dem eigenen Handelsjournal rekonstruiert, `note=reconstructed_from_trades`), Cash 0,24 €, 42 Positionen, Equity 97,24 €, davon 13 ohne frischen Kurs zu Einstand bewertet. Es gab **keine** Aufstockung, keinen Reset und keine Umbuchung. `fund()` zahlt nur in ein Ledger ohne jede Einzahlung, jeden Trade und jede Position; ein leergehandeltes Konto wird nicht wieder aufgefüllt.
- **`PaperArbitrage` stockt nicht mehr automatisch auf.** Ein neues Ledger startet direkt mit dem konfigurierten Betrag; ein bestehendes behält seinen tatsächlichen Saldo. `initial_eur`, `configured_capital_eur`, `capital_mismatch_eur` und `funding` weisen beides getrennt aus. Hauptkonto `data/paper.db`: 250 € gebucht (25 + 225 aus der früheren, dokumentierten Aufstockung), konfiguriert 250, Differenz 0.
- **Neustart verifiziert.** Dienst mehrfach neu gestartet (Port 8766, Datenordner `data`); nach Start der Papier-Ticks und erneutem Neustart blieben `start_capital_eur=99.5323` und **genau eine** `funding`-Zeile. API und Browser zeigen dieselben Werte; der Browser-Smoke-Test las `250,00 € / 99,53 € / 0,24 € / 0,00 € / 81,62 € / 97,35 €` und den Hinweis „7 ohne Kurs · zu Einstand“.
- **Trainingsknopf über die echte API geprüft.** Auf einem isolierten Dienst (Port `8768`, Datenordner `data/train-api-check`) startete `POST /api/training/suite` mit HTTP 202, ein zweiter Start wurde mit **HTTP 409** abgewiesen, `stop` lieferte 202, der Zustand endete als `stopped` (`run_id c01e69beb7fd`) und die Sperrdatei war danach entfernt. Der erste Versuch (`run_id b41838da81c8`) zeigte, dass ein hart beendeter Lauf seine Sperre nicht selbst freigibt; `stop_suite` räumt sie jetzt auf, sobald die gespeicherte PID tot ist (Commit `9b929eb`).
- **Trainingsknopf mit ehrlichen Einzelstatus.** `tools/train_all_models.py` schreibt je Job `trained` / `reused` / `skipped` / `failed` / `probe_failed`, jeweils mit Grund, `run_id`, `artifact_path` und `artifact_hash` in `data/models/train_all_state.json` und `data/models/suite_ledger.jsonl`. Eine prozessübergreifende Sperre `data/models/train_all.lock` (PID + run_id) verhindert Doppelstarts; tote Sperren werden übernommen, die Sperre wird im `finally` freigegeben. Meldet der Zustand `running`, aber die PID lebt nicht, zeigt die API `aborted`.
- **Bot-Inventar sichtbar.** `bot_inventory.py` listet 12 Bots mit Anpassungsart: 6 mit Suite-Schritt (LightGBM, LSTM, PPO, FinBERT, Orderbuch, Qwen), Strategie-Schwarm als eigene Parameter-Suche, 4 feste Regelwerke (Papier-Ticks, Arbitrage, Berater-Netzwerk, Allokator) und die 5-Gate-Schleuse. Die Training-Ansicht rendert `#suite-bots`; ein Bot ohne Lernverfahren wird nie als „trainiert“ ausgewiesen.
- **Echter, begrenzter Trainingslauf.** `run_id 527dbb15de7b`, isolierter Ordner `data/train-check-20261120`, Scope `core`, 2 Märkte, 2021-01-01 bis 2026-11-20, Schritte `lightgbm,lstm,ppo`: LightGBM `trained` (`artifact_hash 7797ac38799c585c`), LSTM und PPO `trained` (`119f8eda25426291`), die übrigen vier `skipped` mit „Nicht angefordert.“, Status `complete`, Sperre freigegeben. Ergebnis: **0 von 2 Märkten qualifiziert**, LSTM 25,00 €, PPO 26,03 € bei 4,52 % Drawdown — Backtest im 25-€-Simulator, **kein** ausgeführter Umlauf. Modellschritt 76,56 s.
- **Gemeinsame Entscheidungsschicht.** `paper_ensemble.py`: drei technische Stimmen, Zwei-Modell-Konsens, Konfliktschwelle 0,7, Risiko zuerst, Abwärtskonsens = Cash, FinBERT ohne Stimme. Die gesicherte Anforderungsskizze `docs/paper-ensemble-test-wip.py.txt` liegt jetzt als `tests/test_paper_ensemble.py` vor und **besteht** (11 Tests).
- **Fairer Benchmark-Harness.** `tools/ensemble_benchmark.py` vergleicht Ensemble, jedes Einzelmodell und Cash auf denselben Fenstern und Kosten. Ohne gespeicherte Pro-Bar-Signale schreibt er `data/models/ensemble-benchmark.json` mit `insufficient_evidence`, `evidence_gaps: ["no_samples"]` und `promotion_allowed=false` — es wurde kein Vergleich erfunden.
- **Nachrichtenhistorie wiederaufnehmbar.** `news_history.py` importiert GDELT DOC 2.0 (frei, ohne Schlüssel) mit kanonischer URL-Deduplizierung, `seen_utc`, Lückenbericht und kausalem Gate `articles_known_at()` (nur `seen_utc <= Entscheidungszeit`). Gemessen: **727 Artikel in 3 von 71 Monaten** (2021-01: 243, 2023-01: 239, 2025-01: 245), 65 Monate fehlen, jeder erfolgreiche Monat ist wegen des 250er-Deckels `truncated`. GDELT drosselt härter als dokumentiert (bei 6 s jede zweite Anfrage HTTP 429); mit 10 s und Backoff 25/50 s liefen einzelne Fenster. Ein vollständiger Backfill 2021–2026 ist **nicht** erfolgt.
- **Nachtraining abgesichert.** `training_governance.py` friert Daten-, Modell- und Config-Hashes ein (`data/models/reference.json`), beurteilt Kandidaten nur mit echten Messwerten (`net_eur`, `max_drawdown_pct`, `trades`), sonst `inconclusive`, und schaltet nie automatisch um. `tools/nightly_train.py` startet begrenzt nur bei neuer Datenversion, Drift ≥ 15 % oder fehlender Referenz und hält 24 h Mindestabstand. Dry-Run im Live-Ordner: `due=true`, Grund „Keine eingefrorene Referenz; erster begrenzter Lauf.“ — bewusst nicht ausgeführt, weil noch kein gemessener Kandidat vorliegt.

### Ausgeführte Befehle und Ergebnisse

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests        # 381 Tests, 2 übersprungen, OK
node --check static/app.js; node --check static/workbench.js            # OK
.\.venv\Scripts\python.exe -X utf8 tools\train_all_models.py --data-dir data\train-check-20261120 `
  --scope core --max-markets 2 --steps lightgbm,lstm,ppo                # run 527dbb15de7b, complete
.\.venv\Scripts\python.exe -X utf8 news_history.py --data-dir data --start 2021-01-01 `
  --end 2026-11-19 --report-only                                        # 727 Artikel, 6/71 Monate besucht
.\.venv\Scripts\python.exe tools\ensemble_benchmark.py             # insufficient_evidence / no_samples
.\.venv\Scripts\python.exe tools\nightly_train.py --data-dir data --dry-run   # due: erste Referenz
```

### Betriebszustand

- Dienst läuft headless auf `http://127.0.0.1:8766`, Datenordner `data`, Papier-Ticks aktiv (42 Positionen). Das native Desktop-Fenster wurde für den Neustart beendet; `Spreadwerk.cmd` erkennt den laufenden Dienst über `/api/health` und öffnet dasselbe Ledger, statt einen zweiten Server zu starten.
- Der letzte Live-Suite-Zustand stammt aus der Zeit vor dem Inventar. Die API ergänzt das Inventar deshalb mit `not_run` / `not_in_suite`, bis der nächste Knopflauf echte Einzelstatus schreibt.
- Bekannte Altfehler, nicht Teil dieses Commits: Autopilot-Zustand `FAILED` ohne laufenden Job; eine 0-Byte-Datei `data/.research-staging/research.lock` vom 18.11.; einige Papierpositionen ohne frischen Quote (werden jetzt als `unpriced`/`stale` ausgewiesen statt die Equity still zu senken).

### Zwei Wege, und was als Nächstes billig zu validieren ist

- **Eigenhandel (Papier):** Nächstes günstiges Experiment ist ein 30-Tage-Shadow-Replay mit echten Börsenquotes, identischen Kosten und mindestens 30 Trades je Politik, gegen Cash und Passiv. Erfolgskriterium vorab: positiver Nettoertrag nach Gebühren, Spread und Slippage bei nicht höherem Drawdown. Kosten: lokale Rechenzeit, keine Echtgeldorder. Erst danach ist die Frage „Eigenhandel“ überhaupt entscheidbar.
- **Research-/Monitoring-Produkt:** Nächstes günstiges Experiment sind fünf halbstrukturierte Gespräche mit Zahlungsbereitschaftstest und ein wöchentlicher, aus den vorhandenen Daten erzeugter Bericht (Abdeckung, Modellstatus, Kostenannahmen, keine Signale). Kosten: wenige Stunden, kein neuer Code. Damit lässt sich prüfen, ob jemand für Transparenz statt für Renditeversprechen zahlt.
- **Keine Gewinnversprechen.** Nach Kosten auf neuen Daten ist Profitabilität weiterhin nicht nachgewiesen.

### Exakter nächster Befehl

Den Knopf einmal vollständig und begrenzt über dieselbe API auslösen, die auch die Oberfläche nutzt (schreibt Live-Artefakte in `data/models` und braucht ~10–20 min):

```powershell
curl.exe -X POST -H "X-Bot-Request: 1" -H "Content-Type: application/json" `
  -d '{"action":"start","scope":"core","max_markets":5}' http://127.0.0.1:8766/api/training/suite
curl.exe http://127.0.0.1:8766/api/training/suite
```

Danach im Handoff prüfen: je Job Status/Grund/Hash, `data/models/suite_ledger.jsonl`, und ob FinBERT/Qwen/Orderbuch wirklich `trained`/`reused` oder ehrlich `skipped`/`failed` melden.

## Trainings-Suite, fokussierte Oberfläche und ein Arbeitsbaum (20. November 2026)

- **Ein Arbeitsbaum:** Die vier Antigravity-Worktrees (`swarm-backend-wiring`, `swarm-frontend-ux`, `swarm-quant-ml`, `swarm-quant-swarm`) enthielten keine eigenen Commits mehr (alle `ahead=0` gegenüber `main`) und wurden entfernt. Es bleibt ausschließlich `main` im Projektordner.
- **Oberfläche:** Vier Tabs — **Übersicht**, **Märkte**, **Training**, **Labor**. Jede Ansicht wird über `data-view` ein- und ausgeblendet; alle bisherigen Panels, Formulare und IDs bleiben im DOM und funktionieren unverändert. Ein Trainings-Dock im Kopf zeigt phasegenau „Training · xx %“, die Trainingsansicht listet alle sieben Modelle mit Einzelstatus. Der Primärknopf heißt **Alle Modelle trainieren**, daneben **Training stoppen**; Qwen-/FinBERT-Einzelschritte liegen eingeklappt unter „Einzelne Schritte“.
- **API:** `POST /api/training/suite` mit `{"action":"start"|"stop","scope":"core"|"all_markets"|"orderbook"|"full_history"}` und `GET /api/training/suite`. Der Dienst startet `tools/train_all_models.py` als Kindprozess, schreibt `data/models/train_all_state.json` (atomar) und `data/models/train_all.log`; der Stopp beendet den Prozessbaum über `taskkill /T`. Der Fortschritt ist zusätzlich unter `strategy.suite` im Dashboard-Snapshot enthalten.
- **Gemessener Lauf** (20.11.2026 ab 17:55 UTC, Port `8766`, Datenordner `data`, `scope=core`, alle sieben Schritte `complete`, 100 %):
  - **FinBERT:** 36 kausale Labels, chronologischer Split 27/8, `time_split_accuracy 0.25` gegen Basis `0.25` und Mehrheitsklasse `0.5` — `beats_baselines=false`, das fine-tunete Modell wird nicht als besser ausgewiesen.
  - **LightGBM:** fünf Kernmärkte (BTC, ETH, SOL, XRP, LINK), **kein** Markt bestand die Freigabe. Endwerte 25,00 / 25,00 / 25,03 / 24,87 / 25,00 €; XRP mit 12,69 % Drawdown.
  - **PyTorch LSTM + scikit-learn:** 25,00 €, kein Umlauf.
  - **FinRL / PPO:** **26,0296 € (+4,12 %)**, 4,52 % maximaler Drawdown — gegenüber Passiv 22,15 € und 20/80-Trend 21,97 €. Das ist ein Backtest-Ergebnis im 25-€-Simulator, kein ausgeführter Umlauf.
  - **Orderbuch-Mikrostruktur:** 267.252 gültige Quotes über 1.440 lückenlose Minuten (`2026-07-01`), `qualified=false`.
  - **Qwen Lokal:** `spreadwerk-qwen:latest` aus `qwen3:4b-instruct-2507-q4_K_M`, Rolle `fast_decision`; CPU-Kalibrator Holdout **0,8205** bei 118 Trainingsbeispielen. Der abschließende Ollama-Probe lieferte nach 86 s kein gültiges JSON. Die Ollama-Adaption ist eine System-Prompt-/Few-Shot-Anpassung, **kein** Gewichts-Fine-Tuning.
  - **KI-Trainer:** NVIDIA NIM, Urteil **`TUNE_FEATURES`** (LSTM-Features und PPO-Drawdown-Strafe verbessern).
  - **Gesamt:** kein Modell bestand die Freigabekriterien; der Modus bleibt `PAPER_ONLY`.
- **Spielgeld:** Haupthandel und Papier-Ticks laufen wieder; 50 geerbte Positionen über fünf Börsen. Zusätzlich hält `data/paper-multi-demo.db` ein breites 250-€-Portfolio über 60 Märkte in EUR/USDT/USDC (einmalige Momentaufnahme, keine Börsenorder).
- **Aufgeräumt:** `data/desktop-profile` (72 MB WebView-Cache), der alte 11-MB-Bericht `crypto_daily.prior-847-markets.json`, ein veraltetes LightGBM-Artefakt und alle `__pycache__`-Ordner wurden entfernt. `data` sank von 550 MB auf 467 MB; `data/models/finbert-local` (419 MB) bleibt als trainiertes Modell erhalten.
- **Reproduzieren:** `python tools/train_all_models.py --data-dir data --scope core` oder der Knopf **Alle Modelle trainieren**. Prüfen: `GET /api/training/suite`, `data/models/train_all_state.json`, `data/models/training_ledger.jsonl`.

### Nachtrag: breiter Lauf, vereinheitlichter Einstieg und ehrliche Kennzeichnung

- **Ein Einstieg (damaliger Stand):** Der Knopf **Alles trainieren** startete die Suite wie der Trainings-Tab (`scope=all_markets`, `max_markets=30`). **Aktuell** startet der Übersichtsknopf den Autopilot-Zyklus; der Training-Tab startet weiterhin die Suite. Siehe den oberen Abschnitt.
- **Stoppen ist dauerhaft:** `stop_suite()` setzt ein Stopp-Flag, beendet den **gesamten Prozessbaum** (`taskkill /F /T`) und schreibt `status="stopped"` in `train_all_state.json`. Ein Testlauf startete, wurde nach 4,2 % gestoppt und hinterließ **0** `train_all_models`-/`strategy_lab`-Prozesse; API und Datei meldeten weiterhin `Gestoppt`. Auch ein Dienstende schreibt vor dem Beenden `stopped`.
- **FinBERT-Metriken:** Die Kachel zeigt jetzt `time_split_accuracy`, `base_accuracy`, `majority_accuracy` und die Label-Aufteilung. Im breiten Lauf: **Holdout 55 %, Basis 55 %, Mehrheit 36 %, 36/11 Labels** — damit ist die frühere Anzeige „Holdout –“ beseitigt. `beats_baselines` bleibt false, weil die Basisgleichheit keine Verbesserung belegt.
- **Qwen:** Der Status lautet bei fehlgeschlagener Abschlussprobe jetzt **`probe_failed`** mit dem Hinweis „Lokale Prompt-Adaption · Probe-Test ohne gültiges JSON“. Der Kalibrator erreichte 0,7143; die Ollama-Adaption bleibt eine Prompt-/Few-Shot-Anpassung, kein Gewichts-Fine-Tuning.
- **Nachrichten:** Neun Feeds werden alle 30 s abgefragt: CoinDesk, Cointelegraph, Reuters Crypto/Markets, AP Business, CNBC Markets, MarketWatch, Bloomberg Markets, Binance News, Fed und EZB. Im Lauf lieferten neun Quellen `ok`/`unchanged`, die EZB ging in Backoff. Die Scores werden über `SentimentCursor.at(bar.end)` kausal dem jeweiligen Kerzen-Zeitpunkt zugeordnet. Eine vollständige Schlagzeilen-Historie für 2021–2026 liegt lokal nicht vor; der Archivzeitraum wächst mit jeder Abfrage.
- **Breiter Vergleich (20.11.2026, `scope=all_markets`, `max_markets=30`):** 25 Märkte mit ausreichender Historie, **0 qualifiziert**. LightGBM schlägt Passiv in **18/25** und Trend in **11/25**, Ø Differenz zu Passiv **+1,695 €**. Die besten Absolutwerte bleiben unter Passiv: NEAR 37,96 € gegen 53,38 €, PEPE 26,75 € gegen 30,46 €, UNI 25,82 € gegen 30,17 €. PPO bleibt bei 26,03 € (DD 4,52 %), LSTM bei 25,00 €. Der positive PPO-Befund ist damit **nicht** als breiter Vorteil bestätigt. Trainer: `KEEP_PAPER`.
- **Benchmark:** `python tools/model_benchmark.py --data-dir data` schreibt `data/models/benchmark.json` und ist über `GET /api/benchmark` abrufbar. Er vergleicht je Markt Strategie, Passiv und 20/80-Trend sowie LSTM/PPO und FinBERT/Qwen.
- **Papierhandel:** `paper_live` startet mit dem konfigurierten Kapital (250 €), bis zu 200 Positionen, 0,5 % je Ticket und 1-€-Mindestticket. Nach dem Neustart liefen 48 Positionen; der breite 250-€-Demo-Bestand bleibt getrennt.

## Automatisches Modelltraining und Gratis-Routen (20. November 2026)

- **Alles trainieren (damaliger Stand):** startete `POST /api/pipeline` mit `{"continuous":true}` und wartete vor dem Start auf frische Börsenkurse. Der aktuelle Autopilot-Zyklus nutzt `POST /api/autopilot`; die Wartelogik auf Live-Quotes bleibt für `scope=everything` erhalten.
- Vollhistorie mit allen Modellen schließt das historische BTC/EUR-Orderbuch aus der öffentlichen Tardis-Monatsprobe ein. Ein geprüfter Bericht für denselben Probetag lässt sich wiederverwenden. Ein isolierter Lauf verarbeitete für den 1. November 2026 126.385 Quotes über 1.440 lückenlose Minuten. Das Modell verfehlte die Freigabekriterien. Der Folgelauf nutzte das geprüfte Modell erneut.
- FinBERT sammelt Kursreaktionen unabhängig vom LightGBM-Live-Worker. Die erste gültige Beobachtung nach dem 30-Minuten-Horizont muss innerhalb von zwei Minuten liegen. Der chronologische Test verwirft Trainingslabels, die erst im Prüfzeitraum verfügbar werden. CPU-Fine-Tuning, erneutes Laden und Scoring wurden isoliert geprüft.
- Automatische Anbieterbereitung verwendet gespeicherte Profile für nachweislich kostenlose Inferenz oder lokale Laufzeiten, darunter passende NVIDIA-Entwicklermodelle und die offiziellen Gratis-Router von OpenRouter und Kilo. Zugewiesene Rollen bleiben erhalten. HTTP 429/503 sperrt die betroffene API-Adresse vorübergehend über ihre Modellvarianten hinweg. Ein echter Review über NVIDIA NIM Lightning lieferte `KEEP_PAPER`. Die Provider bewerten abgeleitete Kennzahlen. Modellgewichte werden lokal trainiert.
- Der Start prüft FinBERTs Nachrichtenwarteschlange sofort. Sind Ollama und ein unterstütztes lokales Modell bereits verfügbar, nimmt der Dienst dieses einmal als Ausweichroute auf.
- Port `8766` mit `data` verarbeitet weiterhin den bereits gestarteten Vollhistorie-Zyklus. Die neue Python-Orchestrierung wird beim nächsten regulären Neustart geladen. Der browserseitige Start bleibt mit dem älteren laufenden Dienst kompatibel. Prüfe vor einem Neustart Archivstatus und Arbeitsverzeichnis. Roharchive, SQLite-Dateien, Schlüssel und Modelle bleiben lokal.

## Live-Chart und Portfolio-Backtest (20. November 2026)

- Dashboard und Desktop teilen Port `8766` und den Datenordner `data`. `/api/health` dient der Wiedererkennung beim Start. Das Dashboard fragt `/api/dashboard` mit kompakten Modell- und Registerdaten ab. Der vollständige Modellbericht ist unter `/api/strategy/report` verfügbar. Die bisherige `/api/state`-Schnittstelle liefert weiter den vollständigen Status.
- Der Live-Chart zeigt Kauf-/Verkaufskurse, die Spanne der Mittelkurse, ein- und ausblendbare Börsen, drei Zeitfenster und einen per Maus oder Pfeiltasten steuerbaren Messpunkt. **Alles trainieren** wechselt zu **Training stoppen** und zeigt die laufende Phase.
- Das Haupt-Spielgeldkonto wurde auf 250 € eingezahltes Kapital aufgestockt. `[paper].capital_eur` in der ignorierten `config.local.toml` legt das Ziel fest. Kontostand, Bestand und vergangene Abschlüsse bleiben in der SQLite-Datenbank. Der Zuschuss zählt weder zu Gewinn noch zu Drawdown. Die Paper-Ticks simulieren Kauf zum Briefkurs und Verkauf zum Geldkurs aus frischen Quotes.
- Der Vollhistorie-Lauf verwendet die ohnehin geladenen Bitvavo-EUR-Tagesdaten für einen Portfolio-Backtest mit 20 % Cash-Reserve, höchstens 10 % je Coin, Börsenmindestmengen und Kostenstress. Auswahl und Fusion aus RSI und 20/50-Trend werden vor dem 60-Tage-Test eingefroren. Zwei zeitlich getrennte Auswahlfenster gehen dem Test voraus. Das heutige Notierungsuniversum begrenzt die Aussage wegen möglicher Survivorship-Verzerrung.
- Der separate Lauf `python tools/basket_backtest.py --end 2026-11-20 --budget 250` fand 424 Notierungen mit Börsenregeln. 354 hatten vollständige Auswahldaten, 43 bestanden die Auswahl, 39 passten ins Budget. Vom 21. September bis 20. November (exklusiv) ergab die Simulation +1,8609 € netto, 3 vollständige Umläufe, 53 wegen Mindestorder verworfene Signale und 1,5063 % maximalen Drawdown. Passives Halten ergab +9,6903 €. Unter Stresskosten wurden andere Orders ausgeführt (+1,9379 € bei 54 Mindestorder-Ablehnungen). Dieser Tageskerzen-Test belegt weder häufige Ausführung noch einen Vorteil gegenüber Halten.
- Der lokale FinBERT-Integrationstest lief durch. Live sammelt der Dienst Kursreaktionen zu Meldungen. Die Oberfläche zeigt den Stand bis zur nächsten automatischen Anpassung. NVIDIA, Kilo und FreeLLMAPI liefern je nach Rolle Beratungsantworten. Die lokale CPU trainiert die Marktdatenmodelle.
- Die Kernphase im echten Dienst trainierte fünf Märkte mit LightGBM sowie PyTorch LSTM und FinRL/PPO für BTC/EUR. Kein Modell bestand die Freigaberegeln. Der erste Vollhistorie-Anlauf mit 14 entdeckten Märkten wurde kontrolliert gestoppt. Ein separater Kontrollabruf fand 1.047 Märkte auf fünf Börsen. Die Pipeline wurde danach neu gestartet. Der Archivplan versucht vorübergehend ausgefallene Quellen einmal erneut.
- Optional kann `SPREADWERK_ARCHIVE_DIR` vor dem Start auf einen vorhandenen, absoluten Windows-Ordner gesetzt werden, etwa einen dedizierten Ordner in Google Drive für den Desktop. Die lokale Sperrdatei bleibt am Datenordner. Nur temporäre Forschungsdateien werden dort abgelegt und nach Verarbeitung entfernt. Die Drive-App kann beim Streaming weiterhin lokalen Cache und Cloud-Papierkorb verwenden. Das Drive-Konto ist im Browser zugänglich. Der lokale Dienst hat derzeit keinen eingebundenen Drive-Ordner.

## Nachrichten und Provider-Abruf (20. November 2026)

- Sechs Nachrichtenfeeds inklusive offizieller EZB-Meldungen. RSS und KI-Router beachten `Retry-After`; Status und Wartezeiten erscheinen im Trainingsbereich. FinBERT verarbeitet die Schlagzeilen lokal. Automatische Kandidaten treten in einem späteren Prüffenster gegen das Basismodell, die häufigste Trainingsklasse und das aktive lokale Modell an. [Details im Modelllabor](ML_LAB.md)
- Der neu gestartete Gesamtzyklus entdeckte 1.047 Märkte und zwei zusätzliche Modellschritte. LightGBM hat bereits BTC/EUR-Tagesdaten auf mehreren Börsen verarbeitet. Vor einem Neustart den aktuell laufenden Job und `data/.research-staging` prüfen. Die Änderungen am laufenden Nachrichten- und Providerdienst werden beim nächsten regulären Neustart geladen.

Stand 19. November 2026 (konsolidiert auf Branch `main`). Projektordner `C:\Users\Win11 Pro\Documents\ChatGPT\Tradingbot`. Die vorherige [Freebuff-Übergabe](../FREEBUFF_HANDOFF.md) erklärt das bestehende Binance/Bitvavo-Prüfkonto. Die [MCP- und API-Anleitung](OPENCLAW.md) beschreibt OpenClaw, Codex, Claude und Freebuff; die [Modell- und API-Anleitung](ML_LAB.md) dokumentiert alle fünf KI-Architekturen, das Trainings-Register und den Allokator; die [Open-Source-Methodenrecherche](GITHUB_RESEARCH.md) ordnet Freqtrade/FreqAI, Hummingbot und FinRL ein.

## Neue Kontext- und Research-Schicht (19. November 2026)

- **Projektkarte:** `python tools/project_graph.py` erzeugt `docs/PROJECT_GRAPH.json` (Module, Importe, API-Pfade, Tests, Dokumentverweise) und die lesbare [Projektkarte](PROJECT_GRAPH.md). Nach Strukturänderungen neu erzeugen; `--check` prüft die Modulzahl.
- **Regime-Gate:** `regime.py` klassifiziert Trend und Volatilität kausal. `model_live.py` blockiert neue `BUY`-Signale im bestätigten Abwärtstrend (`regime_blocked`) und liefert den Regime-Status im Schattenmodell. Tests: `tests/test_regime.py`.
- **FinBERT live:** `news_feed.py` liest CoinDesk, Cointelegraph, Reuters Crypto/Markets (Google-News-RSS) und Fed; Abruf alle 60 s, Meldungen maximal 3 h alt. `news_labels.py` erzeugt echte, zeitgestempelte Labels aus der Mid-Preis-Reaktion nach 30 Minuten (20-bp-Hürde), nicht aus FinBERT-Scores. `model_services.py` löst sie aus den Sekunden-Quotes auf, trainiert ab 30 neuen Labels automatisch in einem privaten Temp-Ordner (kein `research.lock`) und nutzt danach `finbert-local` für Live-Scores. Live verifiziert: alle vier Marktquellen `ok`.
- **Breites Universum:** `GET /api/universe/broad` liefert bis zu 400 liquide Binance-Spotmärkte aus EUR, USDT und USDC, nach EUR-Volumen sortiert. EUR-Märkte sind `native_eur`; USDT/USDC sind `conversion_required` und bewusst nicht `paper_eligible`. Mit `?budget=1000&limit=20` wird eine Research-Aufteilung berechnet; sie ist keine Order. Die bestehende EUR-Ausführung bleibt unverändert. Test: `tests/test_broad_universe.py`.
- **Roadmap:** [docs/ROADMAP.md](ROADMAP.md) rankt die nächsten Schritte nach Nutzen und Aufwand; als Nächstes steht das freie Multi-Provider-Bot-Netzwerk.
- **Video-Auswertung:** [YouTube-Recherche November 2026](VIDEO_RESEARCH_2026-11.md) wertet den vollständigen 3-Stunden-Kurs (79.713 Wörter) und 19 weitere neue Transkripte aus. `tools/fetch_transcripts.py` lädt den 100er-Korpus resumierbar; Roh texte bleiben unter `data/video_transcripts/` (ignoriert).
- **Arbeitsliste:** [TODO.md](../TODO.md) führt offene Punkte (Kill-Linien, Korrelation ≤ 0,6, Triple-Barrier, Nachbartest, Resttranskripte, breites Markt-Universum).

## Ein Knopf: `POST /api/pipeline` (`scope="everything"`)

- Der Knopf **Alles trainieren** in der Übersicht (und der Autopilot-Umfang `everything`) führt eine vollständige Kette aus: Datenprüfung → Archiv-Research (nur wenn kein frischer Bericht vorliegt) → **`full_history`-Training aller öffentlichen EUR-Märkte** (Binance, Bitvavo, Bitstamp, Coinbase + Kraken) mit gleichzeitig übergebenen Echtzeit-Quotes → Walk-Forward-Validierung → **Strategie-Schwarm über alle EUR-Spotmärkte (300.000 Varianten)** → Papier-/Gate-Status → KI-Review → Bericht → **Papierhandel aktivieren** → bereinigtes Backup.
- Die einzelnen Trainings-, Research- und Schwarm-Knöpfe wurden aus der Oberfläche entfernt; der eine Knopf ersetzt sie. **Training stoppen** bricht Modell, Autopilot, Research und Schwarm gemeinsam ab (`POST /api/strategy/cancel`).
- `POST /api/providers/prepare` prüft alle gespeicherten Profile und verdrahtet die Rollen `trainer`/`analyst`, falls sie leer sind. Die angeschlossene KI wird nach jedem Trainingslauf automatisch als Trainer-Auswertung aufgerufen (Fallback-Kette über alle bereiten Profile).
- Aktueller Lauf (19. November 2026, Port `8766`, Datenordner `data`): Zyklus `everything`, `train` läuft mit `scope=full_history`, `all_models=True`. Der zuvor laufende All-Markt-Schwarm wurde abgebrochen; bereits gerechnete Märkte bleiben im Schwarm-Register zwischengespeichert und werden beim Schwarm-Schritt wiederverwendet.

## Einklick-Training und operative KI-Rollen

- `POST /api/strategy` mit `{"scope":"full_history"}` plant einen einmaligen, dauerhaften Auftrag. Er wartet auf laufende Archivarbeit. Der Standardknopf in der Übersicht nutzt denselben Ablauf. Der Schwarm und ausführliche Modellberichte sind im Trainingsbereich einklappbar.
- Die geprüfte Hauptinstanz auf Port `8766` hatte OpenRouter Free als Schnellrolle mit HTTP 429, NVIDIA Nemotron Ultra als Trainer und FreeLLMAPI `auto` als Analyst. Groq war nicht hinterlegt. Gespeicherte Rollen und der Archivlauf blieben erhalten. Die neue Vorschau auf Port `8768` verwendet den separaten Datenordner `data/role-archive-proof`.
- FinBERT bewertete drei echte aktuelle Meldungen im isolierten Test und drei in der Vorschau. Die Vorschau bestätigte getrennte Echtzeit-Sammlung für BTC, ETH und SOL, deren Live-Anpassung beim Prüfmoment noch sammelte. Zeitgestempelte Scores gehören nur in spätere Feature-Zeiträume. Der Trainer liefert Vorschläge und hat keinen Zugriff auf die Ausführung. [Training und Nachrichten](ML_LAB.md)
- Abnahme `full_history`: vier LightGBM-Modelle für SOL/EUR mit zusammen 7.464 Tageskerzen. Alle Rohdatei-Zähler blieben bei null. Die Historie endete vor den neu erkannten Nachrichten, daher hatte dieser Lauf null Sentiment-Zeilen. Kein Modell bestand die historische Freigabeprüfung.
- Der anschließend hinzugefügte Kraken-Abruf lieferte 720 zusammenhängende, abgeschlossene SOL/EUR-Tageskerzen. LightGBM prüfte drei getrennte Abschnitte. Das Modell bestand die Freigabekriterien nicht. Kraken ist auf das öffentliche jüngste Fenster begrenzt.
- [Aktualisierte Untertitelrecherche](VIDEO_RESEARCH_REFRESH.md) dokumentiert 61 Textquellen sowie den validierten Zusatztest mit höheren Kosten. Der SOL/EUR-Probelauf belegte keinen Kandidaten für die Vorwärtsprüfung.

## Spreadwerk 3.0 · Strategie-Schwarm

- [Schwarm-Labor](SWARM_LAB.md) dokumentiert den Einklick-Lauf, die vier öffentlichen EUR-Tagesdatenquellen, die Auswahl aus 300.000 Konfigurationen und die Loopback- und MCP-Schnittstellen. [Video-Auswertung](VIDEO_BPn8QK7epbs.md) belegt die Herkunft der ATR- und Grid-Varianten.
- Der Schwarm und die bestehende Historienauswertung nutzen getrennte Daten. Der Schwarm wartet auf laufende Archiv- und Modelljobs. Fortschritt und marktspezifische Holdout-Sperren liegen in `data/swarm/ledger.db`. Ein weiterer Abschlusstest benötigt mindestens 32 neue geschlossene Tageskerzen, wenn das normale Fenster das bereits ausgewertete Intervall schneidet.
- Port `8766` bediente beim Abnahmetest weiter den Archivlauf in `data`, zuletzt mit 112 von 288 Markt-Tagen. Die Tests des neuen Auftrags liefen auf separaten Loopback-Ports mit eigenen Datenordnern.
- Zwei reale Probeläufe prüften je 300.000 BTC/EUR- und ETH/EUR-Konfigurationen. Der aktuelle ETH-Lauf erreichte 128 genaue Replays und 16 Abschlusstests aus vier Börsen. Kein Kandidat bestand die Weitergabe-Kriterien bei 25 €. Details stehen im [Abnahmebericht des Schwarm-Labors](SWARM_LAB.md#gemessene-probeläufe-am-19-november-2026).
- **Update (`spot-daily-swarm-v4`)**: Fünfte kausale Familie `atr_trend` (SMA-Regimefilter, Donchian-Breakout, kausale Volatilitätskappung und ATR-Trailing-Stop), Drawdown-Penalty in `_screen()` (`> 11 %`) und gemeinsame Train-/Validierungs-Rangfolge in `rank_validation()`. Im isolierten 120.000-Varianten-Benchmark über 7 Kernpaare (28 Märkte, 74.179 Tageskerzen) erreichten Holdout-Finalisten u. a. `Bitstamp:ETHEUR` (`momentum`) `33,32 €` Basis / `32,83 €` Stress (`+8,32 €` realisiert), `Coinbase:LTCEUR` (`atr_trend`) `28,32 €` Basis / `27,76 €` Stress (`7,03 %` DD, `+18,28 €` über Passiv, `+2,83 €` über Trend) und `Bitvavo:SOLEUR` (`atr_trend`) `26,77 €` Basis / `26,00 €` Stress (`4,43 %` DD, `+17,10 €` über Passiv, `+4,79 €` über Trend). `SwarmLab.snapshot()` exponiert `top_candidates` für `#swarm-results-table`; `ChampionStore.evaluate_swarm_run()` übernimmt verifizierte Schwarm-Sieger (`source="strategy_swarm"`).

## Aktueller Betrieb & Konsolidierung auf `main`

- Alle Komponenten — Windows-Desktop (`Spreadwerk.cmd` / `desktop.py`), Browser- & PWA-Oberfläche (`/manifest.webmanifest`), Paper-Arbitrage (`arbitrage.py`), separates Prüfkonto (`qualification.py`), CPU-Modelllabor (`strategy_lab.py`, `model_experiments.py`, `model_services.py`), Mikro-Kapital-Allokator (`allocator.py`), 5-Gate-Schutzschleuse (`live_gate.py`), Multi-Rollen-Provider-Verwaltung (`provider_registry.py`, `model_advisor.py`), MCP-Server (`openclaw_mcp.py`) und lokale Agenten-API (`/v1/models`, `/v1/chat/completions`, `/v1/messages`) — sind im Branch `main` zusammengeführt.
- Standardinstanz unter [http://127.0.0.1:8766](http://127.0.0.1:8766/) (Datenordner `data`; Port `8765` bleibt bewusst frei). Die Vorschau auf `8767` wurde nach der Abnahme gestoppt, damit der Vollauf auf `8766` die CPU allein nutzt.
- Oberfläche: Marke **Spreadwerk.** bleibt oben links; die große `SPREADWERK`-Überschrift wurde entfernt. Ein einziger Trainingsknopf (**Alles trainieren**), deutlich kürzere Hilfetexte, keine doppelten Startknöpfe für Research, Schwarm oder Trainer.
- Vor jedem Neustart laufenden Port und Datenordner prüfen: Ein aktiver Archiv- oder Trainingslauf gehört zum jeweiligen Datenordner (`data/.research-staging`).
- `Spreadwerk-ML.cmd` richtet bei Bedarf die Python-3.12-CPU-Umgebung in `.venv-ml` ein. Desktop-WebView2, Browser und installierbare PWA greifen auf denselben lokalen Dienst zu.
- OpenClaw wurde lokal isoliert mit `qwen3:4b-instruct-2507-q4_K_M` getestet (ohne Änderung des Nutzerprofils): drei deutsche Werkzeugaufgaben korrekt gelöst, ~16–17 s für warme Aufrufe, ~3,19 GB RAM bei Kontext 4.096 auf Intel i5-1240U / 16 GB RAM / Iris Xe.
- `desktop.py` startet nun auch dann nutzbar, wenn WebView2 einmal belegt ist: Ist bereits eine Instanz aktiv, öffnet der zweite Start das Dashboard im Standardbrowser statt ein zweites Fenster am selben WebView2-Profil zu versuchen (`0x800700AA`). Ein belegtes Profil führt zu einem privaten `desktop-profile-<pid>`, ein fehlgeschlagenes WebView2 zu einem Browser-Fallback mit 45-Minuten-Idle-Abschaltung; die Ladezeitgrenze liegt bei 30 s.
- Ollama läuft lokal auf `127.0.0.1:11434` (Modelle `qwen3.5:2b`, `qwen3:4b-instruct-2507-q4_K_M`, `qwen3:0.6b`); OpenClaws Standard-Agent nutzt `ollama/qwen3:0.6b`, für Werkzeugaufgaben wird `nvidia/nemotron-3.5-lightning-30b-a3b` verwendet.

## Einklick-Training, 5 KI-Architekturen, DI-Schutz & Trainings-Register

- Im Dashboard unter **KI-Modelllabor · Einklick-Training & Strategieprüfung** (`#strategy`, standardmäßig aufgeklappt, inkl. Stop-/Abbrechen-Steuerung `#autopilot-stop` / `#strategy-stop` über `POST /api/strategy/cancel`) startet **Training starten** (`POST /api/strategy`) ein einheitliches Training für den gewählten Marktumfang (`full_history`, `all_markets`, `core`, `orderbook`):
  1. **LightGBM** (`strategy_lab.py`, `model_data.py`, `model_features.py`): 20 kausale Features (`FEATURES[0:12]` unverändert + 8 Trend-/Volatilitäts-/Drawdown-Features `trend_20_60`, `close_vs_ema50`, `donchian_pos_20`, `donchian_pos_60`, `vol_ratio`, `ret_60`, `sharpe_20`, `drawdown_60`), L2-/Subsampling-Regularisierung (`lambda_l2=2.0`, `feature_fraction=0.8`, `bagging_fraction=0.8`, `min_data_in_leaf=20`), balancierte Klassengewichte sowie innere gepurgte chronologische Hysterese-Kalibrierung (`select_hysteresis` / `apply_hysteresis`, ohne Zugriff auf `test`). Dadurch sanken im realen 5-Markt-Kernlauf die Drawdown-Sperren von `14/15` auf `4/15` (`BTCEUR` `0/3` Sperren: F0 `26,01 €`, F1 `25,11 €`, F2 `25,00 €`; `ETHEUR` F0 `26,75 €`; `XRPEUR` F1 `31,11 €` Basis / `30,73 €` Stress). `FeatureGuard` (FreqAI Dissimilarity Index, Schwelle `3.5`) stuft Ausreißer-`BUY`-Signale auf `HOLD` zurück (`di_blocked_signals`).
  2. **PyTorch LSTM + scikit-learn** (`model_experiments.py`): Trainiert das 12-Balken-Sequenzmodell mit trainingsseitig gefittetem `StandardScaler`, inversen Klassengewichten, `Dropout(0.2)`, bis zu 12 Epochen mit Early Stopping und innerer Hysterese-Wahl.
  3. **FinRL / PPO** (`model_experiments.py`): Trainiert `DRLAgent` / Stable-Baselines3 PPO (`8.192` Schritte, Churn-/Drawdown-Reward-Shaping im Training, identische `Portfolio`-Ausführung) auf dem 25-€-Gymnasium-Simulator; erreichte auf `BTCEUR` F2 **`26,03 €` Basis (`+4,12 %`, `4,52 %` DD, `10` Umläufe)** und **`25,49 €` Stress (`+1,97 %`, `5,24 %` DD)** gegenüber Passiv (`22,00 €`) und 20/80-Trend (`21,97 €`).
  4. **Orderbuch-Mikrostruktur** (`orderbook_lab.py` & `model_live.py`): Prüft bei Umfang `orderbook` zusätzlich das öffentliche Tardis-1m-Archiv (`BTCEUR`) und speist parallel das 1s-Echtzeit-Schattenmodell (`model_live.py` inkl. `multi_venue_quotes`, `FeatureGuard` `di_blocked`, automatischem Child-Restart bis 5× in `model_services.py` und symbolweiser `BTC · ETH · SOL`-Sekundenanzeige in `#ml-ob-sub`).
  5. **FinBERT** (`sentiment_worker.py`): Wertet englische Finanzschlagzeilen lokal mit `ProsusAI/finbert` auf der CPU aus (440 MB, 1 h Halbwertszeit im Live-Modell) und unterstützt zeitgestempeltes Fine-Tuning.
- **Verifizierte Rohdaten-Bereinigung & Trainings-Register**: `strategy_lab.py` nutzt `ArchiveStaging` (`data/.research-staging`), löscht temporäre Download- und Feature-Puffer direkt nach der Auswertung (`created`, `deleted`, `recovered`, `remaining == 0`, `verified == True`), bereinigt veraltete Modellartefakte (`artifact_gc_deleted`) und protokolliert jeden Lauf dauerhaft in `data/models/training_ledger.jsonl` (angezeigt in `#strategy-ledger-panel` mit historischem Zeitraum `data_from → data_until`, Echtzeit-Quotes, DI-Filter und Löschbestätigung).
- **KI-Trainer-Auswertung (`#strategy-coach`)**: Nach Trainingsende (`on_history_complete`) oder manuell per `POST /api/strategy/coach` bewertet das Trainer-Modell (`model_advisor.training_review`) die Ergebnisse kompakt (`KEEP_PAPER`, `TUNE_FEATURES`, `LOWER_RISK`) mit mehrstufigem Fallback über `provider_registry.trainer_configs()`, deaktiviertem Reasoning-Overflow für `nemotron-3`-Modelle (`enable_thinking=False` bis 512 Tokens) und `<think>`-/Prosa-robuster JSON-Extraktion.

## KI-Anbieter, Rollenverteilung & Schlüsselverwaltung

- `provider_registry.py` enthält u. a. **FreeLLMAPI** (`http://localhost:3001/v1`, editierbare URL, `auto`), **OpenRouter** (`https://openrouter.ai/api/v1`, `:free`-Erkennung, `openrouter/free`), **NVIDIA NIM**, **OmniRoute**, **Groq**, **Kilo AI Gateway**, **Ollama**, **OpenClaw Gateway**, **Bionic**, **LM Studio**, **OpenAI**, **Gemini** und **Anthropic**.
- Im Dashboard (`#providers`) ist das Schlüsselfeld standardmäßig lesbar (`type="text"` mit Umschalter „Verbergen“/„Anzeigen“), zeigt gespeicherte Schlüssel explizit per Badge (`#provider-key-saved`) und `Schlüssel ✓`-Pill und erlaubt **Nur speichern (Schlüssel sichern)** (`activate=false`) auch ohne Modellauswahl.
- Über `#provider-role`, `#provider-roles-bar` und `POST /api/providers/role` werden drei Rollen (`fast_decision`, `trainer`, `analyst`) getrennt gespeichert (`provider_profiles.json`).

## Mikro-Kapital-Allokator & 5-Gate-Schutzschleuse

- `#capital` berechnet über `allocator.py` (`compute_allocation`, `POST /api/allocation`) anhand von Budget (`10–100.000 €`), Max. Coin-Anteil, EUR-Reserve, Mindestordergrößen, Spread, Orderbuchtiefe, Hummingbot-Inventory-Skew, ML-Qualifikation (`+25,0`) und Champion-Status (`+20,0`, aus Walk-Forward oder Strategie-Schwarm) eine umsetzbare Aufteilung. Alle USD-/EUR-Stablecoins (`universe.STABLES` inkl. `USDT`, `USDC`, `DAI`, `USDS`, `USDE`, `USDG`, `RLUSD`, `EURC`, `EURI`, `AEUR` usw.) sind von der Handelsallokation ausgeschlossen.
- `live_gate.py` (`LiveGate`, `POST /api/live-gate`, `data/live_gate.json`) prüft 5 Gates (3 verifizierte Trainingsläufe, Walk-Forward-Qualifikation, >= 5 positive Prüfkonto-Umläufe, Drawdown < 5,0 %, manuelle Freigabe `"ECHTGELD-FREIGABE"` + Kill-Switch) und lehnt verfrühte Entsperrungen mit HTTP `409` ab. Der Modus bleibt strikt `PAPER_ONLY`.
- **Live-Abnahme & laufender Archivschutz**: Da Port `8766` (`data/`) nach Abschluss des 288-Tage-Archivlaufs (`2026-11-19T20:07:15Z`, 550,7 Mio. Updates, `1.176/1.176` Rohdateien gelöscht) einen neuen `scope="all"`-Archivlauf (6.565 Markt-Tage) in `data/.research-staging` ausführte, blieb Port `8766` ununterbrochen aktiv. Die vollständige End-to-End-Browser- und API-Abnahme des neuen `main`-Stands (230/230 Unit-Tests grün, Einklick-Training mit `PPO 26,03 €` / Stress `25,49 €`, `KEEP_PAPER`-Trainer-Review durch `NVIDIA NIM Trainer · nvidia/nemotron-3-ultra-550b-a55b`, `SOLEUR`-Strategie-Schwarm mit Live-Ergebnistabelle `#swarm-results-table` sowie Allokator & 5-Gate-Schleuse) lief auf Port `8767` (`data/preview`). Nach Abschluss des Archivlaufs auf `8766` übernimmt ein regulärer Neustart von `8766` denselben Code-Stand.

## Historische Referenzbefunde (Baseline)

- Früherer 2-Markt-Tageslauf (`BTCEUR`, `ETHEUR`, je 2.148 Binance-Tageskerzen): Beide blieben in allen drei Prüffenstern unter 25 € Startkapital (`qualified=false`).
- Separater Tardis-1m-Orderbuchlauf (`data/models/crypto_orderbook_1m.json`): 267.252 Kursupdates, 1.440 lückenlose Minuten, 1.410 Feature-Beispiele; Basis-Endwerte 25,19 €, 25,00 €, 25,00 € (ein zum Ende markierter Kauf, kein vollständiger Umlauf, temporäres Archiv gelöscht).
- Starttest Live & FinBERT: 442 frische Sekundenbeobachtungen (erste Fit-Charge bei 180 Beispielen) und FinBERT-Testmeldung mit 95,96 % Konfidenz (Kaltlauf ~60 s).

## OpenClaw, MCP & Agenten-API

- **MCP (Stdio)** via `openclaw_mcp.py` und vorgefertigter Projektdatei [`.agents/mcp.json`](../.agents/mcp.json) (mit `--allow-paper-control` für `start_model_study`) für Freebuff, Codex, Claude Desktop und Claude Code. `research` meldet zusätzlich sichere Integer-Zähler `cleanup_deleted` und `cleanup_remaining`.
- **MCP (Streamable HTTP)** unter `POST http://127.0.0.1:8766/mcp` im Dashboard-Prozess; global in OpenClaw registriert als `mcp.servers.spreadwerk`. `openclaw mcp add`/`doctor` werden abgelehnt, solange das Gateway den State besitzt; `openclaw config set` greift live. Verifiziert über einen Agentenlauf, der `spreadwerk__status` aufrief.
- **OpenClaw als Rollen-Provider** (`openclaw_bridge.py`, `http://127.0.0.1:18790/v1`): `openclaw/fast`, `openclaw/trainer`, `openclaw/analyst` rufen `openclaw infer model run --local` auf und sind `fast_decision`, `trainer` und `analyst` zugewiesen (Modelle in `config.local.toml`). Verifiziert: Trainer-Review `TUNE_FEATURES` und Live-Entscheidung `HOLD` kamen über OpenClaw; je Aufruf 12–35 s, deshalb Zeitlimit 110 s (Brücke) bzw. 120 s (lokaler Provider-Client).
- **Keine Gateway-Token in Spreadwerk**: Die Brücke nutzt die OpenClaw-CLI mit deren eigener Authentifizierung; der Gateway-HTTP-Endpunkt (`/v1/chat/completions`) bleibt optional und würde den Gateway-Token erfordern.
- **Loopback-API auf demselben Port (`127.0.0.1`)**:
  - `GET /v1/models` (`spreadwerk-operator`, `spreadwerk-ml-lab`, `spreadwerk-arbitrage`)
  - `POST /v1/chat/completions` (OpenAI-kompatibel)
  - `POST /v1/messages` (Anthropic-kompatibel)
  - Alle Endpunkte erzwingen `Host == 127.0.0.1:<port>`, geben niemals gespeicherte API-Schlüssel zurück und arbeiten strikt im Modus `PAPER_ONLY`.

## Breite Papierausführung, Rat und Validierung (19. November 2026)

- `multi_quote_paper.py`: getrennte Papierbestände pro EUR/USDT/USDC, FX-Umtausch, Teilverkäufe, SQLite-Transaktionen. `tools/multi_quote_demo.py` kaufte live **350 kleine Positionen** aus 1.000 EUR (5 EUR, 288 USDT, 57 USDC); Equity nach Gebühren 998,99 EUR. Das ist eine Papier-Momentaufnahme, keine Börsenorder.
- `bot_network.py`: Research, Risiko, Trainer und Kritiker; JSONL-Bus, Mehrheitsentscheid, kein Orderrecht. Der Rat läuft beratend im `ai_review`-Schritt; Providerfehler stoppen den Zyklus nicht.
- `strategy_risk.py`: Kill-Linie 2× getesteter Drawdown (mindestens +3 pp), 30 verlustreiche Live-Trades oder |Korrelation| > 0,6.
- `strategy_validation.py`: Triple-Barrier (Ziel/Stop/Zeit) und Nachbartest.
- `tests/test_finbert_integration.py` (opt-in): echter 35-Texte-Reaktionskorpus, CPU-Fine-Tuning, danach `--live-batch --model` mit lokalem Modell; `research.lock` unverändert. Laufzeit ca. 36 s mit `.venv-ml`.
- Grenzen und offene Live-Anbindungen: [EXECUTION_LIMITS.md](EXECUTION_LIMITS.md).

## Reproduzierbar weiterarbeiten

1. Syntax und Tests ausführen:
   ```powershell
   .\.venv-ml\Scripts\python.exe -m unittest discover -s tests -v
   python -m unittest discover -s tests -v
   node --check static/app.js
   node --check static/workbench.js
   ```
2. Laufenden Dienst über `GET /api/state` (oder `GET /v1/models`) prüfen. Gespeicherte Modellberichte liegen unter `data/models/crypto_daily.json`, `data/models/experimental-both.json`, `data/models/crypto_orderbook_1m.json` und `data/models/training_ledger.jsonl`.
3. Bei Strategieänderungen neue Prüffenster, chronologische Trennung, Drawdown- und Kostenannahmen (`blocked_by_cost_count`, `max_drawdown_pct`, `cycle_hurdle_bps`) beibehalten. Forschungsmodelle werden niemals automatisch in die Orderausführung übernommen.

## Ein-Klick-Papierstart und eine Backtest-Engine (20. November 2026)

- **Ein Knopf, kein neuer Hauptknopf:** In der Übersicht sitzt neben
  **Handel starten** der sekundäre Knopf **Papier-Ticks**
  (`#paper-live-button`, Statuszeile `#paper-live-state`/`#paper-live-note`).
  Er ruft `POST /api/paper-live` mit `{"action":"start"|"stop"}` auf. Der
  Dienst `paper_live.py` hält das Multi-Quote-Konto, tickt alle 20 s, hält 20 %
  Reserve, nimmt Gewinn/Stop und startet Ollama plus einen beratenden
  Koordinator-Plan. `Spreadwerk-Paper.cmd` macht dasselbe per Doppelklick über
  `tools/paper_live_start.py` (setzt den von der Oberfläche erwarteten Header
  `X-Bot-Request: 1`).
- **Nur eine Backtest-Engine:** `walk_forward.simulate` delegiert an
  `model_portfolio.replay`; die zweite Schleife ist entfernt. `Portfolio`
  akzeptiert dafür Mindestmengen `0`, führt Gewinn/Verlust-Zähler und nimmt ein
  Startkapital. `tools/engine_equivalence.py` vergleicht beide Pfade
  (18 Vergleiche, 0 Abweichungen).
- **Provider:** NVIDIA NIM gilt für die geprüften Nemotron-Modelle als
  `free_tier`; Kilo-Free-Antworten kommen jetzt als Text statt nur als
  Denkprotokoll. Rollen: FreeLLMAPI (schnell), NVIDIA NIM Lightning (Trainer),
  Kilo Free Lightning (Analyst). Rat 4/4, Koordinator ok. Einzelheiten in
  [LOCAL_AI_STACK.md](LOCAL_AI_STACK.md).
- **Walk-Forward, real:** `python tools/walk_forward_all.py --limit 12 --folds 3`
  wertete 8 Märkte mit je 900 Tageskerzen aus (USDT/USDC über den dokumentierten
  EUR-Proxy), 4 Märkte lieferten zu wenige Kerzen. Ergebnis: 0 qualifizierte
  Märkte. Der Lauf bleibt Papier und fördert keinen Kandidaten in die
  Schutzschleuse.
- **Aufgeräumt:** `data/openclaw/runtime` (632 MB npm-Installation, von keiner
  Codestelle referenziert), Schwarm-/Rollen-Proof-Ordner, die alte
  Vorschau-Datenbank, doppelte Backup-Sätze und alle `__pycache__`-Ordner sind
  entfernt. `data` sank von 858 MB auf 223 MB; `data/models` (141 MB) bleibt,
  weil die Trainingsläufe ihre Artefakte selbst bereinigen.

## Hängender Trainingsjob behoben (20. November 2026)

- **Symptom:** Der `everything`-Zyklus `5aa0ce4f15ee4a69afac2c2827ab3329` blieb nach dem
  Vollhistorie-Lauf (847 Märkte; Bericht und Ledger-Eintrag um 06:57 geschrieben) über
  sieben Stunden bei `train` auf 95 % mit „cleanup läuft.“ stehen. `GET /api/autopilot`
  meldete weiter `RUNNING`, `/api/state` lieferte `strategy.history.status = "running"`,
  obwohl kein `strategy_lab.py`-Prozess mehr existierte (`py-spy dump`: kein
  `ml-study`-Thread mehr).
- **Ursache:** Der Lesethread in `ModelServices._history` fing nur `OSError`. Jede andere
  Ausnahme beendete den Thread, ohne den Status zu setzen — auf Windows genügt dafür ein
  `UnicodeDecodeError`, weil das Kind seine Pipe in der ANSI-Codepage beschreibt, der
  Elternprozess aber UTF-8 liest. `Autopilot._wait_models` wartete auf genau diesen Status
  und lief bis zum `EVERYTHING_TIMEOUT` von 72 h weiter.
- **Fix:** `_start_child` startet die Kinder mit `-X utf8` und liest ihre Pipes mit
  `errors="replace"`. Nach dem `complete`-Ereignis wartet `_history` höchstens 90 s und
  beendet einen hängenden Prozess (Bericht und Ledger sind dann bereits geschrieben).
  Unerwartete Ausnahmen setzen `status="error"` samt Meldung, statt den Lauf als `running`
  zurückzulassen. `history_worker_alive()` und die Prüfung in `_wait_models` lassen einen
  Job sofort fehlschlagen, wenn kein Thread mehr läuft.
- **Tests:** `test_history_completion` prüft den Abbruch nach `complete` und den
  Fehlerstatus bei einer Ausnahme, `test_autopilot` den toten Worker. Volle Suite:
  306 Tests grün (2 übersprungen).
- **Betrieb nach dem Fix:** Zyklus kontrolliert abgebrochen (`train` `CANCELLED`, übrige
  Jobs `Zyklus abgebrochen`), Dienst auf Port `8766` mit Datenordner `data` um 13:38 neu
  gestartet. `/api/providers` liefert jetzt `gateway.reason` („Keine gateway.toml und kein
  Provider-Schlüssel in der Umgebung.“). Papier-Ticks (`paper_live`, 50 Positionen) und der
  Haupt-Papierloop laufen wieder; die Pipeline ist bewusst untätig. Der gültige
  Trainingsbericht (847 Märkte, `qualified=false`) bleibt unter
  `data/models/crypto_daily.json` und im Ledger erhalten.

## Weiterarbeiten mit Codex (Stand 20. November 2026)

- **Repo:** Branch `main`, Arbeitsbaum nach diesem Commit sauber. Kein Push, kein Deploy;
  `data/` mit DBs, Ledger, Modellartefakten und Roharchiven bleibt ignoriert und lokal.
- **Dienst:** `http://127.0.0.1:8766`, Datenordner `data`, gestartet über `Spreadwerk.cmd`.
  Gesundheitscheck: `GET /api/state` (Modus `PAPER_ONLY`), `GET /api/autopilot` (kein
  `RUNNING`-Job ohne Fortschritt), `GET /api/providers` (`gateway.reason`).
- **Aktueller Betrieb:** Haupt-Papierloop und Papier-Ticks (`paper_live`, 100 € Budget,
  50 geerbte Positionen) laufen; die Pipeline ist untätig. Der letzte gültige
  Trainingsbericht (847 Märkte, `qualified=false`) liegt in `data/models/crypto_daily.json`;
  der zugehörige Zyklus wurde kontrolliert abgebrochen (`STOPPED`).
- **Prüfen:** `./.venv/Scripts/python.exe -m unittest discover -s tests` (306 Tests,
  2 übersprungen), `node --check static/app.js`, `node --check static/workbench.js`.
- **Neustart:** Erst `POST /api/strategy/cancel`, dann den Prozess beenden und
  `Spreadwerk.cmd` starten. Kein zweiter Trainingslauf auf demselben Datenordner;
  `data/.research-staging/research.lock` gehört zum laufenden Archiv.
- **Fallstricke:** Provider-Schlüssel und `config.local.toml` bleiben lokal. Das
  Respan-Gateway bleibt ohne `gateway.toml` und ohne `OPENAI_API_KEY` /
  `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` aus. Die Vollhistorie über ~1049 Marktschritte
  dauert rund 10 h; der Autopilot bricht jetzt binnen Sekunden ab, wenn der
  Trainer-Thread stirbt, statt bis zu 72 h zu warten.
- **Agenten-Anbindung:** MCP und Agenten-API sind in [OPENCLAW.md](OPENCLAW.md)
  beschrieben (`openclaw_mcp.py`, `.agents/mcp.json`, `POST /mcp` auf Port 8766).
- **Nächste Schritte:** [TODO.md](../TODO.md) und [ROADMAP.md](ROADMAP.md). Offen sind
  u. a. FinBERT-Live-Abnahme (30 Reaktionslabels), Walk-Forward über mehr Märkte und die
  gebündelte Vorhersage-Schicht (LightGBM + LSTM + PPO + FinBERT), weiterhin nur Papier.

## Stand 22. November 2026 · ein Konto, zwei Ansichten, gepaarte Maker-Evidenz

- **Ein Spielgeldkonto:** Das sichtbare Konto ist `paper_live` (`data/paper-multi-live.db`).
  Der alte Arbitrage-Ledger (`data/paper.db`) läuft nur noch als Scanner (`running=False`)
  und wird nicht mehr als Kontostand angezeigt. Die Prüfstrecke heißt in der Oberfläche
  **Ausführungsprüfung** und ist kein eigenes Handelskonto.
- **Dashboard:** `Aufgeräumt` (Standard) vs. `Profi`, gespeichert in
  `spreadwerk.dashboard-mode.v1`. Kontodetails und Systemstatus sind `<details>`;
  News-Band, Weltmärkte und Chart-Fußzeile tragen `calm-optional`. Der separate
  Papier-Ticks-Knopf ist entfallen; der Handelsknopf startet/stoppt PaperLive.
- **Paired Capture:** `tools/orderbook_capture.py` pollt Spot und Perp gleichzeitig und
  schreibt `pair_id`, `pair_ts`, `leg_ts`, `leg_sent_ts`, `skew_ms`. Spot nutzt
  `api.binance.com` (der `data-api`-Spiegel war ~850 ms langsamer). Letzter Lauf:
  333 Paare, Median 29 ms/p95 59 ms, 1 Ausreißer verworfen, 332 gültige Paare im
  Maker-Report (p95 62 ms). `pair_snapshots` verlangt 80 % Abdeckung und p95 ≤ 500 ms;
  die alte sequenzielle Stichprobe liegt unter `data/global/orderbook-unpaired-2026-11-21/`,
  die langsame erste Parallelstichprobe unter `data/global/orderbook-slow-2026-11-22/`.
- **Realistische Gebühren:** Binance Regular 10 bp Spot / 2 bp Perp, mit BNB 7,5 / 1,8 bp.
  Reduced-Annahme 2/2 bp bleibt eine Annahme. Ergebnis: 0 realistische Kandidaten,
  `reduced_survives_realistic=false`, Promotion 0.
- **Forward-Test:** `carry_forward.py`, Registrierung unter
  `data/forward-test/carry-registration.json`, Status `waiting_for_data` (0 Trades,
  keine Freigabe). Täglich nach UTC-Close mit `--refresh` aktualisieren.
- **Weiterhin offen:** historische Orderbuch-Historie für echte Maker-Fills,
  täglicher Forward-Refresh, breiter Walk-Forward. Details:
  [RESEARCH_NEXT_2026-11-22.md](RESEARCH_NEXT_2026-11-22.md).
