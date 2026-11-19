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
- [ ] **Breite Ausführung**: USDT/USDC-Paper-Ausführung mit USDT-Bestand und FX-Pfad; erst
      nach Liquiditäts-/Kostenprüfung. Bis dahin bleiben nur EUR-Märkte handelbar.
- [ ] **Bot-Netzwerk**: freie Provider als Research-/Risiko-/Trainer-/Kritiker-Rat,
      JSONL-Bus, Mehrheitsentscheid, keine Orderberechtigung. Siehe `docs/ROADMAP.md`.
- [ ] **FinBERT-Labels prüfen**: Pseudo-Labels sind Modell-Destillation, kein Goldstandard.
      Später echte Labels aus Kursreaktion (z. B. +30 min) ergänzen und getrennt validieren.
- [ ] **FinRL/PPO**: Im Everything-Lauf trainieren; Reward, Checkpoint-Auswahl und
      Consistency-Gate aus der Video-Recherche dokumentieren.
- [ ] **Vorhersage-Schicht**: LightGBM + LSTM + PPO + FinBERT zu einem nachvollziehbaren
      BUY/SELL/HOLD-Signal mit Konfidenz bündeln; erst Paper, nie automatisch Echtgeld.
- [x] **Video-Transkripte**: 3-h-Kurs (79.713 Wörter) vollständig geparst; 19 weitere
      Transkripte geladen und gescreent; Erkenntnisse in `docs/VIDEO_RESEARCH_2026-11.md`.
- [ ] **Restliche Videos**: 60× keine englische Spur, 18× IpBlocked, 2× deaktiviert;
      mit yt-dlp und alternativen Sprachen erneut versuchen. 100 neue Kandidaten fehlen noch.
- [ ] **Kill-Linien & Korrelation**: 2× schlechtester Test-Drawdown je Strategie und
      Korrelation ≤ 0,6 für neue Strategien brauchen eine Strategie-Registry.
- [ ] **Triple-Barrier + Nachbartest**: Tagesmodelle mit Gewinn-/Verlust-/Zeitbarriere labeln
      und Nachbarparameter im Walk-Forward prüfen.
- [ ] **Projektkarte**: `docs/PROJECT_GRAPH.json` nach jedem Strukturumbau neu erzeugen.
- [ ] **UI schlank halten**: Keine neuen Knöpfe; Details in vorhandenen Klappbereichen.
- [ ] **Laufzeit**: Vollhistorie über ~1049 Marktschritte dauert rund 10 h; währenddessen
      keine zweiten Trainingsläufe auf demselben Datenordner starten.

## Offene Beobachtungen
- Der tiefe `archive_tail`-Lauf startet nach dem Zyklus und blockiert die Pipeline nicht.
- Der Trainingsbericht wird erst nach `archive_tail` geschrieben, damit alle Ergebnisse enthalten sind.
- FinBERT-Fine-Tuning läuft auf der CPU und kann die Live-Scores für einige Minuten pausieren.
- Nach jedem Neustart von Port 8766 den alten Zyklus stoppen, bevor ein neuer gestartet wird.
