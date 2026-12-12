# Spreadwerk · Roadmap-Stand 21. November 2026

Alle zwölf Prüfungen plus der Robustheits-Nachtrag und fünf neue Gates sind
implementiert und auf echten Daten gemessen.
„Fertig“ heißt: Code, Test und Bericht liegen vor – **nicht**, dass ein
Handelsvorteil bewiesen ist. Der vollständige Bericht steht in
[RESEARCH_2026-11-21.md](RESEARCH_2026-11-21.md).

| # | Schritt | Status | Messung / Grenze |
|---:|---|---|---|
| 1 | Cross-Sectional-Rotation hart | **Nicht bestanden** | `rotation_review.py`: 152 Perioden, 9,114 Jahre. 10 bp +1.761,65 %, DD 74,2 %; 20 bp **−1.124,18 pp** gegen Gleichgewichtung; Holdout **−4,72 %**; Kapazität 629.563 € (nur Aktien/Krypto). Futures/Indizes wegen unbekanntem Kontraktmultiplikator ausgeschlossen. |
| 2 | Survivorship-freies Universum | **Blockiert** | `survivorship.py` und `tools/universe_audit.py` sind fertig. Yahoo liefert delistete Ticker nicht (404), Stooq verlangt JavaScript. Register: 0 Titel, `survivorship_complete=false`. Siehe [UNIVERSE.md](UNIVERSE.md). |
| 3 | Commodity-Carry/Term-Structure | **Kern gebaut, Quelle fehlt** | `carry.py`: Roll-Rendite, Curve-State, Kosten, Holdout. Keine Rohstoff-Terminkurven unter `data/global/curves.json` → `insufficient_data`. VIX-Terminstruktur als freie echte Kurve, Signal strikt vom Vortag: +17,07 % gegen Passiv +214,37 %, Holdout −0,47 %. Die frühere gleichtägige Variante war ein Lookahead und ist entfernt. |
| 4 | Post-Earnings-Announcement-Drift | **Nicht robust** | `pead.py`: SEC 8-K Item 2.02, 19 US-Titel, 60 Bars, 20 bp. Gepoolt 201 Tagescluster, +2,30 %, P 0,9845. Placebo (500 Zufallseinstiege) p **0,381**; je Symbol nicht überlappend +1,45 %, global **−0,17 %**. `candidate=false`, `exploratory_candidate=true`, `promotion_allowed=false`. |
| 5 | Kosten-/Ausführungsmodell | **Teilweise kalibriert** | `cost_calibration.py`: Binance-EUR-Buch, 3×8 Snapshot, medianer Krypto-Halbs-Spread **2,68 bp** statt 10 bp. Aktien/Indizes/Rohstoffe/Devisen bleiben statisch. Impact bleibt Modell. |
| 6 | Benchmark-/Horizont-Reset | **Nicht bestanden** | `benchmark_reset.py`: 84 Monate, Beta 0,341. Passiv +221,58 %, same-beta +51,88 %, vol-matched +62,61 %, Policy +14,31 %. Alle drei Exzesse negativ; 1-Jahres-Fenster negativ. |
| 7 | Pairs/Relative Value | **Nicht bestanden** | `pairs_backtest.py`: 64 Kandidaten, 41 mit Trades, 0 bestanden. Bestes: BZ/GC +19,26 % mit 4 Trades, q 1,00. **100 bp Borrow p. a.** auf der Short-Seite; Mindesttrades und FDR verhindern Scheinsieger. Sensitivität 0/300 bp ebenfalls **0 bestanden**. |
| 8 | ECB-FX-Integration | **Verdrahtet** | `ecb_fx.py`: ECB primär, strikt vor dem Bar, 5 Tage für TARGET-Feiertage, Yahoo-Fallback 4 Tage. 7.141 Tage je Währung, Referenzkalender sauber. Die fünf FX-**Preisreihen** bleiben lückenhaft; ECB ist kein OHLC. Siehe [FX_DATA.md](FX_DATA.md). |
| 9 | Meta-Labeling ausweiten | **Negativ** | Einzelmarkt: 5/56 verbessert, 42 ohne Labels, Basis 1.523,06 € → Gate 1.292,13 €. Gepoolt: 0/6 Familien verbessert. Neue Merkmale und Schwellen-Sweep vorhanden; Gate bleibt Prüfwerkzeug. |
| 10 | Intraday/Lead-Lag | **Nicht bestanden** | `leadlag.py`: 38 Tests über Lag 0/1, Gap und Intraday, 60/40-Split, Kosten je Wechsel, BH. 0 bestanden; beste Intraday-Trefferquote 52,8 %, netto −5,2 bp. |
| 11 | News/FinBERT pro Markt | **Wirkungslos** | `news_gate.py`: 727 GDELT-Artikel, 5 Märkte mit genug Abdeckung, 51 zu dünn, 0 blockierte Einstiege. Kein marktspezifisches FinBERT; Lexikon ist ausdrücklich kein Ersatz. |
| 12 | 6–12-Monats-Paper-Forward | **Läuft** | `forward_test.py`: registriert am 2026-11-21T16:09:08Z, 6 Monate, 30 Trades. Stand 12.12.: 21/182 Tage, **9/30** geschlossen, +0,1632 %, DD 0,02 %; die neun Trades stammen aus dem alten 1-€-Sammel-Loop, nicht aus einer registrierten Politik. Der Dienst läuft seit **12.12., 22:39** wieder im Dauerbetrieb (Watchdog, Autostart). Die neue, vorab registrierte Politik `microtrade-z1` (Hash `2e2ed8f0…`, 30 Tage/60 Trades) steht unter [PREREGISTRATION_MICROTRADE.md](PREREGISTRATION_MICROTRADE.md). `promotion_allowed=false`. Siehe [FORWARD_TEST.md](FORWARD_TEST.md). |
| 13 | Risk-Managed Rotation | **Nicht bestanden** | `rotation_risk.py`: vorab registriert, 15 % Vol-Ziel, 15 % DD-Stopp, 2 Perioden Cooldown. 20 bp +225,86 %, DD 24,59 %, aber −2.609,76 pp gegen Gleichgewichtung; Holdout +8,82 %. `changes_failed_verdict=false`. |
| 14 | Deflated Sharpe / Trial-Zähler | **Diagnose** | 164 Trials: Rotation 0,351, PEAD 0,318. Kein Kandidat über der belastbaren Schwelle. |
| 15 | Borrow-/Short-Carry Pairs | **Nicht bestanden** | 100 bp p. a. Short-Leg, aggregate Borrow-Ausgabe; 0 Kandidaten. 0/100/300 bp: jeweils 0 bestanden; Summe der Einzelpaar-Endstände −303,26/−319,94/−352,95 pp. |
| 15a | Schwarm-Kandidat ≠ Freigabe | **Klargetrennt** | `qualified=false`, `holdout_passed=true`, `approved/promotion_allowed=false`, `status=not_approved`; API/UI/Bericht und Legacy-Normalisierung getestet. |
| 15b | Cache-Frische/Punkt-in-Zeit | **Verdrahtet** | `cache_freshness.py`: Quelle + `fetched_at` statt Mtime; SEC 7/30 d, ECB 12 h, lizenzierte Eingaben 30 d; `data_fresh=false` blockiert Kandidaten. |
| 16 | Auktions-/Overnight-Reversal | **Proxy, kein Pass** | 40.380 Trades, 0 echte Auktionsfills, Mittel −0,3762 %, Status `proxy_only`; Quelle fehlt. |
| 17 | Options-implied Skew/VRP | **`insufficient_data`** | Parser und Gate fertig; keine punkt-in-Zeit-Optionskette. |
| 18 | Earnings-Call-Ton/Guide | **`insufficient_data`** | Lexikon/Guide fertig; keine Transkripte mit `available_at`. |
| 19 | Accruals/Qualität | **Negativ** | 17 US-Titel, 120 Monate, −95,91 %, Holdout −2,079 %/Monat; `candidate=false`. |

## Prüfkette

1. **Auswahl:** nur die ersten N−1 Folds. `qualified`, `best`, `families` und die
   Beobachtungsliste entstehen ausschließlich dort.
2. **Holdout:** der letzte Fold wird separat gelesen. `tests/test_global_backtest_selection.py`
   beweist, dass eine Holdout-Änderung die Qualifikation nicht beeinflusst.
3. **Kosten:** marktspezifische Gebühr, Slippage, Spread und Impact; Stress-Fold mit
   doppelten Kosten. Krypto-Spread ist gemessen, der Rest statisch.
4. **Reproduzierbarkeit:** `bot_sizing` fällt von Live-Roster über den anchored Bericht
   auf `docs/bot_roster_snapshot.json` zurück. Die Karte nennt die Quelle.
5. **Erklärung:** `explain.py` nennt den blockierenden Grund; „kein Trade“ ist ein
   gültiges Ergebnis.

## Nächste belastbare Schritte

**Bereits umgesetzt:** Placebo-/Nichtüberlappungs-Gate, vorab registrierte
Risk-Managed Rotation, Deflated Sharpe, Ein-Klick-Gates und Datenretention.
Zusätzlich: Borrow-/Short-Carry für Pairs, Auktions-/Overnight-Gate,
Options-Skew/VRP, Earnings-Ton/Guide, Accruals/Qualität und der Schutz der
Forschungs-Caches vor dem Markt-Cache-Aufräumen.

**Rangfolge für den nächsten Nutzen:**

1. **Borrow-/Short-Carry für Pairs** (neu): Die kurze Seite ist nicht kostenlos;
   ein Titel- und Haltedauer-Modell kann Kandidaten zu Recht aussortieren.
2. **PEAD unabhängig prüfen:** neue Filing-Jahre oder lizenziertes Mid-/Small-
   Cap-Universum; der bisherige Kandidat ist nach dem Placebo zurückgenommen.
3. **Survivorship beschaffen:** lizenzierte Delisting-Quelle; ohne sie bleibt
   Schritt 2 offen.
4. **Rohstoff-Curves beschaffen:** Punkt-in-Zeit-Terminkurve; ohne sie bleibt
   Commodity-Carry `insufficient_data`.
5. **Auktions-/Overnight-Reversal** (neu): anderer, weniger überlaufener
   Horizont; braucht Open/Close- und Auktionsdaten je Venue.
6. **Options-implied Skew / Volatility Risk Premium** (neu): vorwärtsgerichtete
   Risikoprämie; freie, lizenzklare Optionsketten fehlen.
7. **Earnings-Call-Ton/Guide** (neu): PEAD nur um die Überraschung zu bauen ist
   zu dünn; Transkripte sind teuer und punkt-in-Zeit schwierig.

**Weiterhin kein Echtgeld:** `PAPER_ONLY`, 5-Gate-Schleuse zu, kein Push.
