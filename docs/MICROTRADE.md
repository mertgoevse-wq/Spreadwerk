# Mikrohandel: autonomer Spielgeldbetrieb

Stand 11. Dezember 2026. Dieses Dokument beschreibt den vollautonomen
Mikrohandel in Spreadwerk: was er tut, welche Grenzen hart sind, wie man ihn
startet und warum er weiterhin **kein Echtgeld** anfasst.

## 1. Kurzfassung

`microtrade.py` handelt das bestehende Spielgeldkonto
(`data/paper-multi-live.db`) selbstständig mit sehr kleinen Tickets. Der
Dienst kann die Politik beim Start automatisch aktivieren
(`--microtrade` oder `[microtrade] autostart = true`). Danach läuft sie ohne
weiteren Eingriff: Kurse beobachten, Position eröffnen, Take-Profit, Stop,
Zeitstopp oder Mean-Reversion schließen, Journal fortschreiben.

Jede Antwort und jeder Zustand trägt `paper_only: true` und
`order_permission: false`. Es gibt keinen Schlüssel, keine Börsen-API und
keinen Orderpfad. „Vollautonom“ heißt hier: **autonom auf dem internen
Ledger**, nicht autonom am Markt.

## 2. Wie die Politik entscheidet

| Schritt | Regel | Datenquelle |
| --- | --- | --- |
| Beobachten | Mittelkurs je `Börse:Symbol` aus frischen Zwei-Seiten-Kursen | `/api/state`-Feed im Dienst |
| Signal | z-Wert des letzten Kurses gegen die letzten 20 Ticks; Einstieg bei `z ≤ −1,5` | nur vergangene Ticks |
| Filter | Spread ≤ 40 bp, Quote EUR, kein Stablecoin, ein Ticket je Symbol | derselbe Tick |
| Größe | 2 % des Eigenkapitals, mindestens 1 €, höchstens 25 € | Konto-Snapshot |
| Ausstieg | Take-Profit 120 bp, Stop 90 bp, Zeitstopp 900 s, Rücksprung `z ≥ 0,25` | derselbe Tick |
| Kosten | 10 bp Gebühr je Seite im Ledger; Journal weist Brutto und Netto-Schätzung aus | `MultiQuotePaper` |

Die Entscheidung ist kausal: Ein Signal verwendet nur Ticks, die vor dem
Kauf bekannt waren. Ein Test füttert zwei identische Trader mit
unterschiedlich langen Kursreihen und prüft, dass spätere Ticks keine frühere
Entscheidung ändern (`test_a_later_tick_never_changes_an_earlier_decision`).

## 3. Harte Risikogrenzen

Alle Grenzen sind Konfiguration, nicht Empfehlung. Verletzt eine Grenze den
Betrieb, blockiert der Motor **neue Einstiege**; Ausstiege laufen weiter.

| Grenze | Standard | Wirkung |
| --- | --- | --- |
| `daily_loss_limit_pct` | 3,0 % | keine Einstiege mehr bis zum nächsten UTC-Tag |
| `kill_drawdown_pct` | 10,0 % | Kill-Switch: Einstiege gesperrt, Bestand wird beim nächsten Tick glattgestellt |
| `max_positions` | 25 | Positionsdeckel |
| `max_per_symbol` | 1 | keine doppelte Coin-Position über zwei Börsen |
| `max_exposure_share` | 60 % | gebundenes Kapital |
| `max_entries_per_hour` / `_day` | 60 / 400 | Schleifenschutz |
| `min_seconds_between_entries` | 15 s | kein Tick-Feuerwerk |
| `cooldown_after_stop_seconds` | 60 s | Pause nach einem Stop |
| `max_spread_bps` | 40 bp | illiquide Kurse werden ignoriert |

Der Kill-Zustand wird in `data/microtrade-state.json` gespeichert und
überlebt einen Neustart. Ein gesperrter Bestand wird auch nach dem Neustart
beim nächsten Tick glattgestellt; die Sperre löst sich **nicht** selbst.
Zurück geht es nur mit
`POST /api/microtrade {"action":"reset","confirm":"MIKRO-NEUSTART"}` oder
`python tools/microtrade.py --reset --confirm MIKRO-NEUSTART`.

Fehlt für eine offene Position ein frischer Kurs, bewertet der Motor sie mit
dem zuletzt gesehenen Bid und markiert den Kurs als `price_stale`. Eine noch
nie bewertete Position zählt zu Einstand. Dadurch löst ein fehlender Kurs
keine falsche Tagesverlust-Sperre aus und die Position bleibt im Buch.

Beim Stoppen der Politik stoppt auch der Papier-Loop. Das ist Absicht: Ein
gestoppter Mikrohandel darf das Konto nicht still an den alten Ticket-Loop
übergeben, der sofort wieder in jeden beobachteten Markt kauft.

## 4. Bedienung

### Oberfläche

Übersicht → **Kontodetails** → **Mikrohandel**. Ein Schalter startet oder
stoppt die Politik, die Zeile zeigt Status, realisierten Nettoertrag, Trades,
Trefferquote, Tagesergebnis gegen das Limit und den letzten Sperrgrund.
**Notaus** sperrt sofort und stellt glatt. **Neu scharf** entsperrt nur nach
der Eingabe von `MIKRO-NEUSTART`.

### API

| Aufruf | Zweck |
| --- | --- |
| `POST /api/microtrade {"action":"start"}` | Papier-Loop und Mikrohandel starten |
| `POST /api/microtrade {"action":"stop"}` | beides stoppen |
| `POST /api/microtrade {"action":"kill"}` | Notaus: sperren und glattstellen |
| `POST /api/microtrade {"action":"reset","confirm":"MIKRO-NEUSTART"}` | nach Prüfung wieder scharf machen |
| `GET /api/state` | enthält `microtrade` (Konfiguration, Grenzen, Journal, Statistik) |

### Kommandozeile

```powershell
.\.venv\Scripts\python.exe tools\microtrade.py --status
.\.venv\Scripts\python.exe tools\microtrade.py --start
.\.venv\Scripts\python.exe tools\microtrade.py --report
.\.venv\Scripts\python.exe tools\microtrade.py --stop
.\.venv\Scripts\python.exe tools\microtrade.py --kill
```

### Autonom starten

```powershell
.\.venv\Scripts\python.exe app.py --microtrade
```

oder in `config.toml`:

```toml
[microtrade]
autostart = true
```

Der Dienst startet dann beim Hochfahren Papier-Loop und Mikrohandel. Ein
Neustart liest den gespeicherten Zustand: Peak-Equity, Kill-Sperre, offene
Positionen und Zähler bleiben erhalten. Ein Neustart hebt keine Sperre auf.

## 5. Was im Betrieb zu lesen ist

`GET /api/state` → `microtrade` liefert:

- `active`, `halted`, `halt_reason`, `entries_blocked`: warum gerade nicht
  gehandelt wird.
- `equity_eur`, `pnl_eur`, `realized_eur`, `fees_eur`, `drawdown_pct`: Konto
  und Kosten.
- `day.pnl_pct` gegen `day.loss_limit_pct`: Abstand zur Tagesgrenze.
- `rates.entries_last_hour` gegen `max_entries_per_hour`.
- `stats.trades`, `win_rate`, `expectancy_bps`, `avg_gross_bps`,
  `profit_factor`: Journal-Auswertung. `expectancy_bps` ist bereits um die
  geschätzten Rundlaufkosten (20 bp) bereinigt.
- `journal`: die letzten 20 Abschlüsse mit Grund, Haltedauer und P&L.
- `limits.exposure_eur` gegen `max_exposure_eur`.

Ein positiver `expectancy_bps` über wenige Trades ist kein Vorteil. Erst
viele Abschlüsse über mehrere Tage und ein Vergleich gegen Cash und passives
Halten erlauben eine Aussage. Bis dahin bleibt der Modus `PAPER_ONLY`.

## 6. Warum kein Echtgeld

Die Projektregeln (`AGENTS.md`) verbieten Broker- und Exchange-Schlüssel,
Live-Orders und den Forward-Fill von Preisen. Dazu kommt der gemessene
Forschungsstand: In der Übergabe steht für jede geprüfte Familie und jeden
Schwarm-Lauf **0 Freigaben**. Mikrohandel mit 10 bp Gebühr je Seite braucht
einen Vorteil von mehr als 20 bp je Umlauf; die vorhandenen Läufe zeigen
diesen Vorteil nicht.

Was für echtes Geld fehlt, in dieser Reihenfolge:

1. **Messung über Kalenderzeit.** Der Mikrohandel muss Wochen mit echten
   Börsenkursen laufen, mit denselben Kosten und ohne Eingriff.
2. **Vergleich.** Gegen Cash und gegen passives Halten auf demselben Fenster;
   ohne diesen Vergleich ist ein positives Ergebnis nur Marktbewegung.
3. **Fill-Realismus.** Paper füllt zum gestellten Kurs. Ein Maker-/Queue-Modell
   und ein Audit der Fills fehlen weiterhin (offener Punkt im Handoff).
4. **Lizenz und Ausführung.** Echtgeld braucht einen lizenzierten Handelsplatz,
   Keys, Steuern und Betrieb. Keines davon ist Teil dieses Projekts.

Der Live-Gate (`live_gate.py`) bleibt deshalb zu. Er prüft drei verifizierte
Trainingsläufe, einen walk-forward qualifizierten Markt, fünf positive
Umläufe im Vorwärtskonto und Drawdown unter 5 %. Aktuell ist keines der
Kriterien erfüllt.

## 7. Grenzen des Moduls

- **Long-only, EUR.** Kein Short, keine USDT/USDC-Ausführung, kein FX-Umlauf.
- **Tick-Signal, kein Prognosemodell.** Der z-Wert ist eine kurzfristige
  Abweichung, keine Vorhersage. Bei Trendmärkten kauft er fallende Kurse.
- **Optimistische Fills.** Es gibt keine Orderbuch-Simulation für diese
  Tickets; der Kurs ist der beste gestellte Zweiseitenkurs.
- **Ein Prozess.** Zwei gleichzeitig laufende Dienste auf demselben
  Datenordner verhindert die Workspace-Sperre.
- **Kein Steuersatz, keine Teilausführung** außer dem vollen Verkauf der
  Position.

## 8. Tests

`tests/test_microtrade.py` prüft 25 Fälle: fehlende Kurse, Ticketgrenzen,
Spreadfilter, ein Ticket je Symbol, Positions- und Stundendeckel,
Take-Profit, Stop, Zeitstopp, Mean-Reversion, Tagesverlust, Kill-Switch,
Glattstellung nach einem Neustart, beide Handelsgebühren, Reset-Phrase,
Neustart-Persistenz, Kausalität und die `PAPER_ONLY`-Kennzeichnung.
`tests/test_microtrade_service.py` prüft vier Fälle über `PaperLive` und die
HTTP-API.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_microtrade -q
```

## 9. Nächster belastbarer Schritt

Den Mikrohandel **eine Woche unbeaufsichtigt** auf dem Dienst laufen lassen,
danach `tools/microtrade.py --report` auswerten: Anzahl Abschlüsse,
Netto-Erwartung je Trade, Trefferquote, maximaler Drawdown und die Zahl der
Tage, an denen die Tagesgrenze gegriffen hat. Erst dieser Lauf entscheidet,
ob die Parameter geändert werden. Bis dahin gilt: Papier ist Papier.
