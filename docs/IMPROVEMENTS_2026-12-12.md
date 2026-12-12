# 50 Verbesserungen · 12. Dezember 2026

Alle Punkte sind umgesetzt und im Arbeitsbaum vorhanden. Jeder Punkt nennt die
Datei, in der er sitzt. Keine Änderung öffnet einen Orderpfad; der Modus bleibt
`PAPER_ONLY`.

## Betrieb und Watchdog

| # | Verbesserung | Datei |
| --- | --- | --- |
| 1 | Dienstprüfung mit Timeout und JSON-Kontrolle | `service_ops.py` · `health()` |
| 2 | Watchdog startet den Dienst nach einem Absturz neu | `service_ops.py` · `watch()` |
| 3 | Hänger-Erkennung: Health antwortet, Herzschlag ist alt | `service_ops.py` · `_watch_loop()` |
| 4 | Neustartgrenze 20 pro Stunde mit 5-Minuten-Pause | `service_ops.py` |
| 5 | Watchdog-Log mit Rotation (512 kB × 3) | `service_ops.py` |
| 6 | Einzelinstanz-Sperre für den Watchdog | `service_ops.py` · `watchdog.lock` |
| 7 | Verwaiste Sperrdatei nur entfernen, wenn sie frei ist | `service_ops.py` · `clear_stale_lock()` |
| 8 | Dienst-Log in `data/ops/service.log` statt im Nichts | `service_ops.py` · `start_service()` |
| 9 | Stopp-Flag für einen sauberen Watchdog-Stopp | `service_ops.py` · `request_stop()` |
| 10 | Dienst über PID beenden und Erreichbarkeit prüfen | `service_ops.py` · `stop_service()` |
| 11 | Doctor: Python, venv, Rechte, Speicher, Port, Registrierung | `service_ops.py` · `doctor()` |
| 12 | Status-CLI mit Dienst, Tick, Watchdog, Autostart | `tools/ops.py` |
| 13 | Status-CLI zeigt die Registrierung mit Hash | `tools/ops.py` |
| 14 | Autostart-Manifest mit Hash der Startdatei | `service_ops.py` · `autostart.json` |
| 15 | Autostart entfernen prüft die eigene Markierung | `service_ops.py` · `remove_autostart()` |
| 16 | Herzschlag alle 10 s aus dem Motor | `app.py` · `_loop()` |
| 17 | Herzschlag-Modul ohne Abhängigkeiten, schreibt atomar | `heartbeat.py` |

## Release-Hülle

| # | Verbesserung | Datei |
| --- | --- | --- |
| 18 | Eine Versionsquelle für alle Anzeigen | `version.py` |
| 19 | `/api/health` liefert Version, Modus, Datenordner, Startzeit | `app.py` · `health()` |
| 20 | Laufzeit (`uptime_s`) und letzter Tick mit Alter | `app.py` · `health()` |
| 21 | Registrierung im Health-Payload | `app.py` · `health()` |
| 22 | `database_ok` und `disk_free_mb` als billige Vorflugwerte | `app.py` · `health()` |
| 23 | `--version` auf der Kommandozeile | `app.py` |
| 24 | Proprietäre Lizenz mit Satz „keine Anlageberatung" | `LICENSE` |
| 25 | Fremdkomponenten und Quellen getrennt dokumentiert | `NOTICE` |
| 26 | CI: Kompilieren, Node-Syntax, Testsuite, Demo-Smoke | `.github/workflows/ci.yml` |
| 27 | Installer: venv, Abhängigkeiten, Verknüpfung, Autostart, Start | `install.ps1` |
| 28 | Doppelklick-Installer | `Install-Spreadwerk.cmd` |
| 29 | Deinstallation mit optionalem Datenlöschen | `uninstall.ps1` |
| 30 | Changelog mit SemVer | `CHANGELOG.md` |
| 31 | Betriebsanleitung mit Status, Logs, Fehlerbildern | `docs/OPERATIONS.md` |

## Demo-Modus

| # | Verbesserung | Datei |
| --- | --- | --- |
| 32 | `--demo` startet ein leeres Papierkonto ohne Netz | `app.py` · `main()` |
| 33 | Feste, deterministische Zwei-Seiten-Kurse | `demo_mode.py` |
| 34 | Demo überspringt Modelle, Weltmärkte, Autopilot, Forward-Refresh | `app.py` · `start()` |
| 35 | Demo schreibt nur in `demo/`, nie in `data/` | `app.py` · `main()` |
| 36 | Demo zeigt 100 € Guthaben, 0 Trades, 0 Positionen | `app.py` · `main()` |
| 37 | Sichtbarer Demo-Hinweis im Startlog | `app.py` |
| 38 | Eigene Demo-Anleitung | `demo/README.md` |

## Vorab-Registrierung

| # | Verbesserung | Datei |
| --- | --- | --- |
| 39 | Politik als Dokument mit Regel, Größe, Kosten, Grenzen | `preregistration.py` |
| 40 | SHA-256 über kanonisches JSON | `preregistration.py` · `digest()` |
| 41 | Einmal-Schreiben; zweiter Aufruf ändert nichts | `preregistration.py` · `register()` |
| 42 | Abgleich der laufenden Konfiguration gegen das Dokument | `preregistration.py` · `verify()` |
| 43 | Abweichung nennt die betroffenen Parameter | `preregistration.py` |
| 44 | Enddatum aus dem Horizont | `preregistration.py` · `status()` |
| 45 | Alttickets zählen nicht als Politik-Trades | `microtrade.py` · `stats()` |
| 46 | Getrennter Politik-Zähler und getrennte Erwartung | `microtrade.py`, `preregistration.py` |
| 47 | Registrierung im Betriebsstatus | `service_ops.py` · `status()` |

## Daten und Oberfläche

| # | Verbesserung | Datei |
| --- | --- | --- |
| 48 | `POST /api/paper-live` Aktion `flatten` mit Bestätigung | `app.py` |
| 49 | Glattstellen verkauft nur zu frischen Bid-Kursen | `paper_live.py` · `flatten_all()` |
| 50 | Version und Tick-Alter im Footer, rot ab 5 Minuten | `static/app.js`, `static/index.html`, `static/style.css` |

## Was diese Liste nicht ist

Keine dieser Änderungen ist ein Handelsvorteil. Sie machen den Betrieb
sichtbar, den Start wiederholbar und die Registrierung prüfbar. Die
Profitabilität bleibt offen und wird nur durch Kalenderzeit und einen
bestandenen Vorwärtstest beantwortet.
