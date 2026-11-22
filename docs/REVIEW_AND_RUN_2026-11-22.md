# Review 93eb7c7, täglicher Forward-Refresh und Autopilot-Lauf · 22. November 2026

**Modus:** `PAPER_ONLY`. Kein Ergebnis hier ist eine Orderfreigabe oder ein
Profitabilitätsnachweis. **Promotion: 0.** Die 5-Gate-Schleuse bleibt zu.

## 1 · Frischer Blick auf Commit 93eb7c7

Der Commit hat die richtige Richtung (ein PaperLive-Konto, zwei Ansichten,
gepaarte Snapshots, vorab registrierter Forward-Test). Beim Durchgehen fielen
aber mehrere Stellen auf, an denen die Vereinheitlichung nur halb vollzogen war:

| Fund | Wirkung | Behebung |
|---|---|---|
| `/api/live-gate` las `self.account.snapshot()` | Die Schutzschleuse bewertete den eingefrorenen Arbitrage-Ledger statt des sichtbaren PaperLive-Kontos. | Nutzt jetzt `_paper_account_snapshot()`. |
| `autopilot._paper` und `_paper_summary` lasen `self.account.snapshot()` | Der Autopilot-Bericht zeigte ein anderes Konto als das Dashboard. | Beide nutzen jetzt `_paper_account_snapshot()`. |
| `autopilot._activate` setzte nur `app.running = True` | Der Abschluss des `everything`-Zyklus meldete „Papierhandel aktiv“, ohne den PaperLive-Motor zu starten. | `_activate` ruft jetzt `_start_paper()` auf und meldet den echten `paper_live.running`-Status. |
| `_analyze` schrieb `self.account.preference` | Die KI-Empfehlung landete in einem Ledger, das mit `running=False` nie ausführt. Ein toter Ausführungspfad, der wie Orderrecht aussah. | Entfernt. KI-Rat ist jetzt ausdrücklich nur Anzeige (`route=None`). |
| `/api/optimize` rief `_set_running(True)` | Das Aktivieren der Research-Optimierung startete implizit den Paper-Handel. | Entfernt. Research startet kein Konto mehr. |
| `openclaw_mcp.status` hatte einen Fallback auf `running` | Für alte Snapshots sinnvoll, aber irreführend, wenn beide Flags auseinanderlaufen. | Fallback bleibt nur für Kompatibilität; `paper_running` ist die Quelle. |

### Paarungs-Gate

`maker_execution.pair_snapshots()` war inhaltlich korrekt: neue Zeilen werden
über `pair_id`/`pair_ts` gepaart, Ausreißer über 500 ms werden verworfen, und
ein Satz ohne gemeinsame Paar-Metadaten fällt **nicht** still auf Zeitstempel
zurück. Zwei Fälle waren aber nicht getestet:

- unterschiedliche `pair_ts` bei gleichem `ts` (kein Paar, kein Fallback),
- eine Seite mit Paar-Metadaten, die andere ohne (kein Fallback).

Beide Tests sind ergänzt. Der Fallback bleibt ausschließlich für alte,
vollständig ungepaarte Zeilen.

### Forward-Test

- Der laufende UTC-Tag ist jetzt ausgeschlossen. Vorher konnte ein Refresh um
  00:15 UTC den noch offenen Tagesbar als Exit verwenden. Jetzt zählen nur
  abgeschlossene UTC-Tage; `last_day` ist der letzte geschlossene Tag.
- Ein fehlgeschlagener Refresh, der auf einen alten Cache zurückfällt, wird als
  `warnings` und `data_fresh=false` ausgewiesen, nicht als frischer Lauf
  verkauft.
- Der Report wird über `carry_forward.write_report()` atomar geschrieben; CLI
  und Scheduler nutzen denselben Pfad.

### Tote Pfade und Sonderfälle

- `route`-Variable und der `can_control`-Block in `_analyze` sind entfernt.
- `_set_running` räumt keine Legacy-Präferenzen mehr auf; es setzt nur noch den
  Kompatibilitätsstatus.
- `test_optimizer` prüft jetzt die neue Semantik: Optimierung aktiviert
  Research, nicht den Paper-Handel.

## 2 · Täglicher Paper-Forward-Refresh nach UTC-Close

`forward_refresh.py` läuft als Thread im Dienst und startet den registrierten
BTC/ETH/XRP-Test **täglich um 00:15 UTC**, also nach dem Binance-Tagesclose.

- Fällig ist ein Lauf, sobald der Tagesschluss vorbei ist und für diesen Tag
  noch kein erfolgreicher Lauf existiert.
- Ein fehlgeschlagener Lauf wird nach 30 Minuten erneut versucht.
- Der Zustand liegt unter `data/forward-test/refresh-state.json`:
  `last_attempt_at`, `last_success_at`, `last_status`, `last_error`,
  `last_warning`, `abort_candidates`, `closed_trades`, `next_run_at`.
- Der normale Bericht liegt unter `data/backtests/carry-forward.json`.
- Abbrüche werden zusätzlich als Warnung ins Dienstlog geschrieben.
- Der Scheduler ändert niemals die Registrierung und setzt niemals
  `promotion_allowed=true` oder `orders>0`.

**Erster Lauf:** 22.11.2026, 15:58 UTC (Dienststart). Ergebnis
`waiting_for_data`, 0 geschlossene Trades, keine Abbrüche, `data_fresh=true`.
Nächster Lauf: **23.11.2026, 00:15 UTC**. Es gibt noch keinen abgeschlossenen
UTC-Tag nach dem Registrierungsdatum 22.11.2026; der Test füllt sich erst mit
den Tagesdaten der Folgetage.

## 3 · Neue Idee mit dem höchsten Wert: kontinuierliche Paar-Evidenz

Die größte offene Lücke ist weiterhin echte Maker-Fill-Historie. Ein einzelner
5-Minuten-Capture beantwortet die Frage nicht. Deshalb ist der erste Baustein
einer **begrenzten kontinuierlichen Aufzeichnung** umgesetzt:

```powershell
.\.venv\Scripts\python.exe -X utf8 tools\orderbook_capture.py --data-dir data `
  --symbols BTCUSDT,ETHUSDT,XRPUSDT --markets spot,perp `
  --hours 24 --seconds 600 --interval 10 --keep-days 30
```

- `--hours` zeichnet über den angegebenen Zeitraum wiederholt auf.
- `--keep-days` verwirft beim Prüfen Zeilen, die älter als die Frist sind;
  `prune_snapshots()` schreibt die JSONL-Datei atomar neu.
- Empfohlen für Dauerbetrieb: drei Symbole, 10-s-Intervall, 600-s-Blöcke,
  30 Tage Aufbewahrung. Das bleibt klein genug für den lokalen Rechner.
- Der Maker-Report liest dieselben Dateien; es ist keine neue Datenbank nötig.
- Noch **nicht** gestartet: Der laufende Autopilot hat Vorrang. Der nächste
  Schritt ist ein 24/7-Lauf nach dem Zyklus und ein täglicher Maker-Report.

## 4 · Brainstorm: die wertvollsten nächsten Schritte

Ranking nach erwartetem Erkenntnisgewinn pro Aufwand, nicht nach „was sich gut
anfühlt“. Nichts davon ist eine Freigabe.

1. **Forward-Test wirklich laufen lassen und Abbrüche sichtbar machen**
   (umgesetzt). Ohne tägliche Daten ist der Test nur eine Registrierung. Das ist
   der billigste Weg, aus einer Annahme echte Vorwärtsevidenz zu machen.
2. **Kontinuierliche Paar-Evidenz mit begrenzter Aufbewahrung** (erster
   Baustein umgesetzt). Sie ersetzt keine lizenzierte L2-Historie, aber sie
   sammelt über Wochen echte Queue-, Spread- und Adverse-Selection-Beobachtungen
   für genau die drei Kandidaten.
3. **Paper-Fill-Audit** (neu). Die PaperLive-Trades werden gegen das
   konservative Queue-Modell geprüft: Wie viel des ausgewiesenen Papier-P&L
   überlebt, wenn ein Fill erst nach Level-Räumung oder Queue-Verbrauch zählt?
   Das ist die direkte Antwort auf „ist das Papierkonto optimistisch?“.
4. **Ein-Konto, eine Politik** (neu). Das PaperLive-Konto hält derzeit bis zu
   200 kleine Tickets quer über alle Quotes. Das ist kein interpretierbares
   Experiment. Eine vorab registrierte Politik mit höchstens einer Handvoll
   Positionen, klaren Haltezeiten und einem Cash-Benchmark würde die
   Kontokurve erst aussagekräftig machen.
5. **Research-Trial-Registry** (neu). Jeder Test, jede Variante und jede
   Parameteränderung wird mit Trial-Zähler und Zeitstempel registriert; die
   Gates lesen den Zähler für Deflated Sharpe und FDR. Das verhindert, dass die
   vielen kleinen Looks als ein sauberer Test durchgehen.
6. **Kapazitäts-/Liquiditätsprüfung für Carry** (neu). Die angezeigte
   Top-of-Book-Größe wird gegen die geplante Positionsgröße gestellt. Bei 100 €
   ist das nicht der Engpass, bei 10.000 € oder 100.000 € schon. Die
   Paar-Snapshots liefern die Daten bereits.
7. **Täglicher Scorecard gegen Cash und Passiv** (neu). PaperLive-Equity,
   Startkapital und BTC-Buy-and-Hold über dasselbe Fenster, nach Kosten. Eine
   ehrliche Stop-Entscheidung braucht diesen Vergleich, nicht nur die eigene
   Kurve.
8. **Lizenzierte Orderbuch-Historie** (bereits bekannt, aber weiterhin teuer).
   Nur sie kann die REST-Paarung durch echte Sequenz- und Queue-Daten ersetzen.
   Ohne Budget bleibt Punkt 2 die beste lokale Näherung.

**Begonnene Umsetzung:** Punkt 1 ist vollständig verdrahtet, Punkt 2 als
bounded recorder mit Prune-Test. Punkt 3 ist der nächste kleine Schritt, sobald
genug Paper-Trades und Paar-Snapshots im selben Zeitfenster liegen.

## 5 · Autopilot-Lauf mit `continuous=true`

- **Start:** 22.11.2026, 15:58:23 UTC
- **Zyklus:** `75e14ce8533a47689259473450597883`
- **Umfang:** `scope=everything`, `all_models=true`, `continuous=true`,
  `wait_for_quotes=true`
- **Status beim Schreiben:** `RUNNING`, 2/12 Jobs erledigt (`data_check`,
  `train_core`), Job 3 (`train`, Full History) bei 12,3 % und 30/1050 Märkten
  (16:37 UTC). Danach folgen Validierung, Research-Gates, Schwarm,
  Papier/Gates, KI-Review, Aktivierung, Cleanup, Archiv und Bericht.
- **Promotion:** 0. Der Lauf darf Berichte und Papierstatus erzeugen, aber
  keine Orderfreigabe.

**Review-Fund während des Laufs:** `strategy_lab.training_market()` ruft für
jeden Markt `archive_training.training_market()` und damit `fetch_market()` auf;
es gibt keinen langlebigen Tageskerzen-Cache für die Vollhistorie. Die
Archiv-Staging-Daten werden nach dem Cleanup verworfen. Deshalb lädt jeder
`everything`-Lauf alle 1050 Märkte erneut von den Börsen. Der aktuelle Lauf
braucht bei etwa 50 s pro Markt grob **14–15 Stunden**; der frühere 80-Minuten-
Lauf hatte offenbar noch warme Staging-Daten. Das ist kein Abbruch, aber ein
Kandidat für den nächsten Infrastrukturschritt: ein begrenzter,
punkt-in-Zeit-fähiger Tageskerzen-Cache für das Training.

Der Abschlussstatus, die Laufzeit, Jobfehler und der Modellstatus werden nach
dem Zyklus in Abschnitt 6 nachgetragen. Ein `continuous`-Lauf hat kein
natürliches Ende; beobachtet wird der erste vollständige Zyklus bis `READY`
oder `FAILED`. Danach bleibt der nächste Zyklus geplant.

## 6 · Beobachtungsstand des Laufs

**Beobachtet bis 16:37 UTC** (39 Minuten Laufzeit): 2/12 Jobs abgeschlossen,
`train` bei 12,3 %, 30/1050 Märkte, keine Fehler im `train.log`, 12 Ereignisse
ohne Fehlerstufe, `paper_running=false`, **0 Promotion**. Der Lauf läuft weiter; ein
vollständiger Abschluss ist bei der aktuellen Rate erst nach mehreren Stunden
zu erwarten. Der Monitor schreibt jede Minute nach `data/autopilot-monitor.log`
und endet bei `READY`, `FAILED`, `STOPPED` oder `CANCELLED`. Der Dienst und der
Monitor bleiben nach diesem Turn aktiv; es gibt keine automatische
Benachrichtigung, der Stand ist über den Log und `/api/autopilot` prüfbar.

## 7 · Validierung

- Fokussierte Tests: `tests.test_single_paper_account`,
  `tests.test_orderbook_pairing`, `tests.test_carry_forward`,
  `tests.test_forward_refresh`, `tests.test_autopilot`, `tests.test_optimizer`
  → **43 Tests OK**.
- Gesamtsuite: **657 Tests, 2 übersprungen, OK**.
- `node --check static/app.js`, `node --check static/workbench.js` OK.
- `git diff --check` ohne Fehler.
- Der Autopilot-Test war unter paralleler Last einmal knapp am 30-s-Timeout
  (`cleanup` noch RUNNING); allein und in der Gesamtsuite lief er durch. Das
  ist ein Test-Timing, kein beobachteter Jobfehler.
