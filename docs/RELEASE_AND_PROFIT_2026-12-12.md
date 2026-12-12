# Release und Profit · Stand 12. Dezember 2026

Dieses Dokument beantwortet zwei Fragen: **Was ist der ehrliche Stand?** und
**welcher Weg führt zu einem releasefähigen oder profitablen Produkt?**
Es ist kein Renditeversprechen. Der Modus bleibt `PAPER_ONLY`.

## Kurzfassung

- **Technisch** ist Spreadwerk reif: rund 30.200 Zeilen in 92 Modulen,
  38 Werkzeuge, 98 Testdateien, 45 API-Pfade, ein bedienbares Dashboard.
- **Als Handelsprodukt** ist es nicht releasefähig und nicht profitabel.
  Kein einziger Prüfpunkt der Roadmap ist ein bestandener Handelsvorteil.
  Vier Punkte sind durch fehlende Daten blockiert, der Rest ist negativ oder
  wartet. **0 Promotion, 0 Echtgeld.**
- **Der Betrieb steht.** Der Dienst antwortet am 12.12. nicht auf
  `/api/health`; die Sperrdatei ist verwaist. Der letzte Papier-Trade war am
  **22.11.2026, 20:19**. Seit 20 Tagen kommt keine neue Evidenz hinzu.
- **Der bestehende Forward-Test ist nicht leer, aber nicht aussagekräftig:**
  **9/30 Trades**, realisiert **+0,1632 %** seit dem 21.11. Diese neun Trades
  stammen aus dem alten Sammel-Loop mit 1-€-Tickets, nicht aus einer
  registrierten Politik.
- **Die entscheidende Zahl ist das Kapital:** 99,53 € eingezahlt, rund 97 €
  Equity zu Einstand. Bei 3 % Gewinn im Monat sind das **3 € im Monat**. Ein
  Handelsgewinn ist in dieser Größe kein Geschäft, unabhängig von der Strategie.
- **Deshalb zwei getrennte Ziele:** Software-Release (in 4–6 Wochen machbar)
  und Handelsvorteil (nicht in 4–6 Wochen machbar). Beides zu vermischen ist
  der Grund, warum das Projekt seit einem Monat stillsteht.

## 1. Gemessener Ist-Stand

| Bereich | Stand am 12.12.2026 | Beleg |
|---|---|---|
| Code | rund 30.200 Zeilen, 92 Module, 38 Werkzeuge, 98 Testdateien, 45 API-Pfade | `*.py`, `tools/`, `tests/`, `app.py` |
| Tests | Gesamtsuite grün: **687 Tests, 2 übersprungen**, 142 s (12.12. geprüft) | `python -m unittest discover -s tests` |
| Dienst | nicht erreichbar auf `127.0.0.1:8766` | `curl /api/health` → 000 |
| Papierkonto | 1.348 Trades (20.–22.11.), 719 Käufe, 629 Verkäufe, 90 offene Positionen | `data/paper-multi-live.db` |
| Papier-Umsatz | 1.921 € Nominal, **1,92 € Gebühren**, Equity ≈ 97 € zu Einstand (Einzahlung 99,53 €) | `trades`, `funding`, `positions` |
| Mikrohandel | **nie gelaufen**: `data/microtrade-state.json` fehlt | Dateisystem |
| Forward-Test Konto | 21/182 Tage, **9/30 Trades**, +0,1632 %, DD 0,02 %, `insufficient_trades` | `forward_test.py --status` |
| Forward-Test Carry | registriert 22.11., **0/6 Trades**, letzter Refresh 22.11. | `data/forward-test/refresh-state.json` |
| Research | 0 Kandidaten, 0 Watchlist, 0 bestandene Holdouts | `data/backtests/research-summary.json` |
| Maker-Fills | 0 realistische Kandidaten bei 8,5/2,8 bp | `maker-fill.json` |
| Git | `main` ist **33 Commits vor `origin/main`**, kein Push | `git status -sb` |
| Release-Hülle | kein `pyproject.toml`, keine `LICENSE`, kein CI-Workflow, keine Version | Projektwurzel |
| Verteilung | Windows-only `.cmd`-Starter, Python 3.11+ und WebView2 nötig | `Spreadwerk.cmd` |
| Oberfläche | 4 Tabs, 2 Ansichten, deutsch, ein Nutzer, kein Onboarding | `static/` |
| Recht | keine Lizenz, keine AGB, keine Abgrenzung zu Anlageberatung | – |
| Sperrdatei | `data/spreadwerk.lock` ist 0 Byte und verwaist | Dateisystem |

### Was die Zahlen bedeuten

- **1.921 € Umsatz in drei Tagen auf 90 Positionen à 1 €** ist kein Experiment,
  sondern Rauschen. Bei 10 bp je Seite kostet jeder Umlauf 20 bp. Ein Gewinn
  müsste größer als 0,2 % je Trade sein, nur um die Gebühr zu decken.
- **1,92 € Gebühren bei 99,53 € Einzahlung** sind 1,9 % des Kontos in drei
  Tagen. Hochgerechnet ist das ein Gebührenproblem, kein Signalproblem.
- **9 geschlossene Forward-Trades** sind der erste echte Vorwärtspunkt, aber
  sie gehören keiner definierten Politik. Ohne Registrierung sagen sie nichts
  über eine Strategie aus.
- **Zwei Forward-Tests mit zusammen 9 Trades** sind keine ausreichende
  Vorwärtsevidenz. Kalenderzeit lässt sich nicht abkürzen; man kann sie nur
  verstreichen lassen.

## 2. Fünf Lücken, in der Reihenfolge ihres Schadens

### L1 · Der Betrieb steht (größter Schaden, kleinster Aufwand)

Der Dienst ist aus, die Sperrdatei ist verwaist, der letzte Trade war am
22.11., 20:19. Damit stehen der tägliche Refresh, der Autopilot und der
Mikrohandel. Drei Wochen Kalenderzeit sind unwiederbringlich weg.

**Wirkung:** Jede Aussage über Profitabilität bleibt auf dem Stand vom 22.11.
**Behebung:** Autostart, Watchdog, Tagesbericht per Log, klare Anzeige
„letzter Tick vor X Minuten" im Dashboard, verwaiste Sperrdatei beim Start
entfernen. Aufwand: ein Tag.

### L2 · Kein interpretierbares Experiment

Das Papierkonto hält 90 Positionen à 1 € über alle Börsen und Quotes. Niemand
kann sagen, welche Politik diese Kurve erzeugt hat. Der Mikrohandel ist
implementiert, aber nie gelaufen. Die neun Forward-Trades sind FIFO-Treffer auf
diesem Sammel-Loop, kein Test einer Regel.

**Wirkung:** Auch mit laufendem Dienst entsteht keine Aussage, weil das
Experiment nicht definiert ist.
**Behebung:** **eine** vorab registrierte Politik, feste Größe, feste Märkte,
festes Ende, Vergleich gegen eine gleich große Exposition. Aufwand: ein Tag
plus Laufzeit.

### L3 · Kein Release-Artefakt

Es gibt keine Version, keine Lizenz, keine Installation außer einem
`.cmd`-Skript, keinen CI-Lauf, keinen Changelog, keinen Weg zurück
(Backup/Restore), keinen Export und keine Onboarding-Seite. Ein Fremder kann
das Projekt auf einem sauberen Windows-Rechner nicht in 15 Minuten starten.

**Wirkung:** Das Projekt ist ein privates Forschungsarchiv, kein Produkt.
**Behebung:** Release-Hülle (Abschnitt 4). Aufwand: 1–2 Wochen.

### L4 · Kosten- und Kapitalgrenze

Bei 100 € Kapital und 20 bp Rundlaufkosten braucht jede Politik mehr als
20 bp Vorteil je Umlauf, nur um null zu erreichen. Bei 250 Umläufen im Jahr
sind das 50 € Gebühren auf ein 100-€-Konto, also die Hälfte des Kapitals.
Selbst ein echter Vorteil von 2 % im Monat ergibt 2 € im Monat.

**Wirkung:** „Profitabel" ist bei diesem Kapital keine erreichbare Größe.
Entweder steigt das Kapital nach einem belegten Vorteil, oder das Geld kommt
aus dem Produkt, nicht aus dem Handel.

### L5 · Das Produkt verkauft Forschung, nicht Rendite

Der stärkste Teil von Spreadwerk ist nicht die Strategie, sondern die
**Prüfkette**: Kausalität, Kosten, Holdout, Placebo, Deflated Sharpe,
Forward-Test, ehrliche Sperre. Das ist ein seltenes und verkaufbares Gut –
aber es ist heute nicht als Produkt verpackt, sondern als 30 Markdown-Dateien
und 45 API-Pfade.

### Was bereits gut ist

Die Prüfkette ist der wertvollste Teil und darf beim Release nicht weichen:
Kausalitätstests über alle Familien (`tests/test_strategy_lookahead.py`),
getrennte Auswahl und Holdout (`tests/test_global_backtest_selection.py`),
marktspezifische Kosten, Placebo- und Deflated-Sharpe-Diagnose, ein einziges
Papierkonto, harte Grenzen im Mikrohandel und Tests, die einen gesperrten
Bestand nach einem Neustart glattstellen. Das ist mehr Disziplin, als die
meisten Handelsprojekte haben. Es fehlt die Verpackung, nicht die Sorgfalt.

## 3. Drei Wege — und was jeder wirklich einbringt

| | Weg A: Handelsvorteil | Weg B: Software-Produkt | Weg C: Prüfdienstleistung |
|---|---|---|---|
| Was verkauft wird | Rendite auf eigenes Geld | Papier-Trading-Cockpit mit Prüfprotokoll | Research-Audit für Teams |
| Zielgruppe | niemand (kein Beleg) | ambitionierte Privatanleger, Trading-Lehrer | Fonds, Family Offices, Lehre |
| Aufwand bis zahlender Kunde | 12+ Monate, ungewiss | 4–6 Wochen | 6–8 Wochen, 5 Gespräche zuerst |
| Ehrliche Chance | niedrig | mittel | mittel bis niedrig |
| Kapital nötig | 10.000 €+ für relevante Beträge | 0 € | 0 € |
| Rechtliches Risiko | Handelsplatz, Steuern, Keys | gering, wenn keine Anlageberatung | gering |
| Messbar in 30 Tagen | nein | ja (Installation, 5 Gespräche) | ja (Angebot, Absage, Zusage) |

**Empfehlung:** Weg B als Release-Pfad, Weg A nur als ein einziges,
vorab registriertes Experiment weiterführen. Weg C ist die Option, wenn sich
zeigt, dass Privatnutzer nicht zahlen, Institutionen aber die Prüfkette wollen.

**Warum nicht A zuerst?** Weil 100 € Kapital und 0 Belege beides verhindern.
Ein Handelsvorteil lässt sich mit 100 € nicht in Geld verwandeln. Er lässt sich
nur in Evidenz verwandeln – und Evidenz ist der Rohstoff für B und C.

## 4. Empfehlung: v1.0 „Spreadwerk Paper"

Ein lokales Windows-Programm, das ein Papierkonto führt, jede Entscheidung
erklärt und **beweist, was nicht funktioniert**. Kein Signalverkauf, keine
Renditeaussage, keine Anlageberatung. Der Satz auf der Startseite lautet:
„Spreadwerk handelt Spielgeld und zeigt dir, welche Strategie die Prüfung
nicht besteht."

### Definition of Done für v1.0

1. **Start in einem Schritt:** Installer oder portables ZIP, Python und
   Abhängigkeiten gebündelt, Doppelklick startet Dienst und Fenster.
2. **Version sichtbar:** `GET /api/health` liefert `version`, `data_dir`,
   `mode`, `paper_only`, `started_at`.
3. **Lizenz und Recht:** `LICENSE`, `NOTICE` für die 28 Fremd-Skills und für
   alle gebündelten Pakete (pywebview, Modellartefakte), klarer Satz „keine
   Anlageberatung". Impressum und AGB, sobald eine Website oder ein Shop
   dazukommt.
4. **CI:** ein Workflow, der bei jedem Push Tests und `node --check` ausführt.
5. **Demo-Datenordner:** `--data-dir demo` startet mit leerem Konto und
   Beispieldaten, ohne Netz. Ein Fremder sieht in 60 Sekunden ein Konto.
6. **Onboarding:** drei Sätze und ein Knopf „Papierkonto starten".
7. **Backup/Restore:** ein Knopf exportiert Ledger, Berichte und Konfiguration
   als ZIP; Import stellt es wieder her.
8. **Export:** Trades und Journal als CSV, Monatsbericht als PDF.
9. **Betriebssicherheit:** Watchdog, sichtbarer „letzter Tick", sauberer
   Neustart nach Absturz, Logrotation, kein stilles Scheitern.
10. **Update und Datenmigration:** versioniertes Datenbankschema mit
    Migrationsschritt beim Start, Update über eine neue Programmversion ohne
    Verlust des Ledgers, feste Stelle für Hilfe und Fehlerbericht.
11. **Ehrliche Grenzen im Produkt:** ein Panel „Was dieses Programm nicht
    kann" mit den fünf Lücken aus diesem Dokument.
12. **Verkauf rechtlich sauber:** Preis inklusive Mehrwertsteuer, Zahlungs-
    gebühren einkalkuliert, Widerrufsrecht für digitale Güter, Datenschutz-
    satz „alles lokal, keine Telemetrie", Codesignatur gegen SmartScreen.
13. **Deinstallation:** ein Skript entfernt Dienst, Autostart und Daten.
14. **Push und Tag:** `origin/main` aktuell, Tag `v1.0.0`, Changelog.

### Abnahmetest

Ein Mensch, der das Projekt nicht kennt, installiert es auf einem frischen
Windows-Rechner und sieht in **unter 15 Minuten** ein laufendes Papierkonto mit
Erklärung. Scheitert das, ist v1.0 nicht fertig.

## 5. Fünf Wochen bis zur Entscheidung

| Woche | Ziel | Ergebnis | Abnahme |
|---|---|---|---|
| 1 | Betrieb und Evidenz | Dienst läuft dauerhaft, Watchdog, Autostart, Tagesbericht; **eine** Politik vorab registriert | 7 Tage ohne Ausfall, 1 Registrierung mit Hash |
| 2 | Release-Hülle | Version, Lizenz, CI, Installer, Demo-Ordner, Backup/Export | Fremdtest-Installation unter 15 Minuten |
| 3 | Produkt-Kern | Onboarding, „Was es nicht kann"-Panel, PDF-Monatsbericht, Fehlerseiten | Ein Laie versteht Konto, Kosten und Sperre ohne Erklärung |
| 4 | Vertriebstest | 5 Gespräche mit Zielgruppe, Preisabfrage, einseitiges Angebot | 5 Gespräche, Zahlungsbereitschaft dokumentiert |
| 5 | Entscheidung | Messung auswerten, Verkaufsversuch starten oder Weg beenden | schriftliche Entscheidung mit Zahlen |

Das 30-Tage-Experiment aus Abschnitt 6 endet in Woche 5. Es entscheidet nicht
in Woche 4. Deshalb die fünfte Woche.

## 6. Das eine Experiment, das über Handel entscheidet

Vor dem Start festschreiben, danach nicht ändern:

- **Politik:** eine einzige, benannte Regel (z. B. Supertrend 14/3 auf
  BTC/EUR und ETH/EUR, Ausstieg über ATR-Stopp).
- **Größe:** 10 € je Ticket, höchstens 2 Positionen, keine Parameteränderung.
- **Laufzeit:** 30 Kalendertage oder 60 geschlossene Trades, je nachdem was
  zuerst endet.
- **Kosten:** 10 bp Gebühr je Seite plus gemessener Spread, keine Rabatte.
- **Benchmark:** **gleiche Exposition**. 20 € in Bitcoin, Rest Cash, auf
  dieselbe Kontogröße gerechnet. Nicht das ganze Konto gegen Bitcoin.
- **Erfolg:** Netto > 0 nach Kosten **und** besser als die gleiche Exposition
  in Bitcoin **und** maximaler Drawdown < 5 %.
- **Abbruch:** 3 Verluste in Folge, Drawdown > 5 %, Datenlücke > 24 h,
  oder weniger als 10 Trades in 30 Tagen.

### Was dieses Experiment nicht kann

Bei 30 Trades und einer Streuung von etwa 150 bp je Trade liegt der
Standardfehler bei rund 27 bp. Sicher messbar ist erst ein Effekt von etwa
**80 bp**. Ein Vorteil von 20 bp bleibt im Rauschen. Das Experiment ist ein
**Smoke-Test**: Es kann eine schlechte Politik sauber beenden, aber einen
kleinen Vorteil nicht beweisen. Dafür braucht es 100 oder mehr Trades und
mehrere Monate. Genau das muss vor dem Start im Dokument stehen, sonst wird
aus einem Zufallsergebnis wieder ein „Champion".

## 7. Profitrechnung ohne Illusion

| Quelle | Annahme | Ergebnis |
|---|---|---|
| Eigenhandel, 100 € | 20 % im Jahr (sehr gut) | **20 €/Jahr** |
| Eigenhandel, 100 € | 3 % im Monat (unrealistisch) | **3 €/Monat** |
| Eigenhandel, 33.000 € | 3 % im Monat | 1.000 €/Monat, braucht aber belegten Vorteil |
| Software, Einmalkauf | 29 € × 50 Käufer, brutto | 1.450 € |
| Software, Einmalkauf | nach 19 % MwSt. und Zahlungsgebühren | **≈ 1.150 €** vor Support und Steuern |
| Software, Abo | 9 €/Monat × 30 Nutzer | 270 €/Monat brutto |
| Prüfdienstleistung | 1 Audit à 1.500 € | 1.500 € |

Die einzige Zeile, die ohne belegten Handelsvorteil erreichbar ist, ist die
Software. Deshalb ist der Release der kürzere Weg zum Geld – nicht der
Handelsvorteil. 50 Käufer sind für ein Nischenprogramm ohne Marketing bereits
ein gutes Jahr, kein sicherer Plan.

## 8. Was jetzt nicht hilft

- Neue Strategien auf denselben 56 Märkten suchen. Das erhöht nur den
  Trial-Zähler.
- Den Holdout öffnen oder die FDR-Schwelle senken.
- Weitere Modelle trainieren, bevor eine Primärfamilie nach Kosten besteht.
- 1-€-Tickets über 90 Märkte als „Betrieb" bezeichnen.
- Echtgeld mit 100 € und ohne Vorwärtsevidenz.
- Features bauen, bevor ein Fremder das Programm starten kann.

## 9. Entscheidungen (Stand 12. Dezember 2026)

1. **Ziel:** beides getrennt. Weg B (Produkt) ist der Release-Pfad; Weg A
   (eigenes Konto) läuft als **ein** vorab registriertes Experiment mit.
2. **Kapital:** **20 €**, und erst dann, wenn der Mikrohandel über
   Kalenderzeit nachweislich nach Kosten positiv war. Kein Echtgeld aus dem
   bisherigen Papierlauf. Die 20 € sind eine Obergrenze, keine Zielgröße.
3. **Betrieb:** **24/7** auf diesem Rechner, mit Watchdog und Autostart. Die
   Grenze steht in [OPERATIONS.md](OPERATIONS.md): Der Autostart greift nach
   der Windows-Anmeldung. Ohne angemeldeten Benutzer startet Windows nichts.

Offen bleibt nur die Zeit für Vertrieb und Fremdtest. Ohne diese Angabe
bleibt die Wochenplanung eine Vermutung.

## 10. Umsetzung am 12. Dezember 2026

**Woche 1 ist geliefert.** Der Dienst läuft seit **22:39** im Dauerbetrieb:
Watchdog (`tools/watchdog.py`) startet und prüft ihn alle 15 s, der Autostart
liegt in `%APPDATA%\...\Startup\Spreadwerk Dienst.cmd`, der Herzschlag in
`data/ops/heartbeat.json`. Ein Hänger wird an einem Herzschlag älter als
120 s erkannt, nicht nur an einem toten Prozess.

**Die eine Politik ist vorab registriert:** `microtrade-z1`, Laufzeit
12.12.2026 bis 11.01.2027 oder 60 geschlossene Politik-Trades.

```
Hash 2e2ed8f034e0c22b87d8dbbf29f4bca2068bbfbed5b5144a71389081e60f6c35 (sha256)
```

Der Hash deckt das kanonische JSON-Dokument. `tools/preregister.py --status`
prüft Datei-Hash und die laufende `[microtrade]`-Konfiguration; jede
Parameteränderung wird als Abweichung mit Namen gemeldet. Details:
[PREREGISTRATION_MICROTRADE.md](PREREGISTRATION_MICROTRADE.md).

**Abweichung, offen benannt:** Beim Start lagen 90 Positionen aus dem alten
1-€-Loop im Konto. Der Motor übernimmt und schließt sie über seine
Ausstiegsregeln. Diese Abschlüsse stehen mit `adopted: true` im Journal und
zählen **nicht** als Politik-Trades. Der Zähler startet deshalb bei 0/10.

**Woche 2 ist ebenfalls geliefert:** Version `1.0.0` in `version.py` und in
`/api/health`, `LICENSE`, `NOTICE`, CI-Workflow, `install.ps1`,
`Install-Spreadwerk.cmd`, `uninstall.ps1`, `CHANGELOG.md` und der
Demo-Datenordner `demo/`. Der Demo-Start wurde ohne Netz geprüft: Health
meldet `version 1.0.0`, `demo: true`; das Konto zeigt 100 € Cash,
0 Positionen und 0 Trades.

**50 Verbesserungen** sind in [IMPROVEMENTS_2026-12-12.md](IMPROVEMENTS_2026-12-12.md)
nummeriert und mit ihrer Datei belegt. Sie ändern keinen Orderpfad.

**Erste Messung (23:07 UTC, rund 28 Minuten Laufzeit):** 24 Politik-Trades,
89 übernommene Alttickets geschlossen, Netto **−0,1376 €**, Erwartung
**−32,61 bp** je Trade, maximaler Drawdown **0,14 %**. Der Lauf steht auf
`running`. Die Abbruchgrenzen (60 Trades, 3 Verluste in Folge) liest der Motor
jetzt aus der Registrierungsdatei; vorher waren sie nur dokumentiert. Nach
24 Trades ist das kein Urteil, aber die erste Zahl, die nicht aus dem alten
Sammel-Loop stammt. Sie zeigt in dieselbe Richtung wie die Forschung: Die
Kosten sind größer als der gemessene Vorteil.

Was weiterhin offen ist: ein Fremdtest auf einem sauberen Rechner (Abnahme
für v1.0), die 30 Tage Kalenderzeit und die Produktentscheidung aus
Abschnitt 9.

## Belege

`docs/AGENT_HANDOFF.md`, `docs/ROADMAP.md`, `docs/MICROTRADE.md`,
`docs/FORWARD_TEST.md`, `docs/RESEARCH_NEXT_2026-11-22.md`,
`data/paper-multi-live.db`, `data/backtests/research-summary.json`,
`data/forward-test/refresh-state.json`, `forward_test.py --status`,
`git log`, `git status -sb`.
