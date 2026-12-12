# Betrieb · 24/7 auf einem Windows-Rechner

Stand 12. Dezember 2026. Diese Anleitung beschreibt den Dauerbetrieb des
Papierdienstes. Sie enthält keinen Broker, keinen Schlüssel und keinen
Orderpfad.

## Was läuft

| Teil | Datei | Aufgabe |
| --- | --- | --- |
| Dienst | `app.py` | Dashboard, Papier-Ledger, Mikrohandel, HTTP auf `127.0.0.1:8766` |
| Watchdog | `tools/watchdog.py` | startet den Dienst, prüft ihn alle 15 s, startet nach Absturz neu |
| Autostart | `%APPDATA%\...\Startup\Spreadwerk Dienst.cmd` | startet den Watchdog nach der Anmeldung |
| Herzschlag | `data/ops/heartbeat.json` | Zeit des letzten Motor-Durchlaufs |
| Watchdog-Herzschlag | `data/ops/watchdog-heartbeat.json` | Zeit des letzten Watchdog-Durchlaufs |
| Dienst-Log | `data/ops/service.log` | Startausgabe und Fehler des Dienstes |
| Watchdog-Log | `data/ops/watchdog.log` | Start, Neustart, Hänger (rotierend, 512 kB × 3) |

Der Dienst schreibt den Herzschlag alle 10 Sekunden. Der Watchdog startet neu,
wenn der Prozess fehlt, `/api/health` nicht antwortet oder der Herzschlag
älter als 120 Sekunden ist. Mehr als 20 Neustarts pro Stunde lösen eine Pause
von 5 Minuten aus, damit eine kaputte Installation nicht in einer Schleife
läuft.

## Befehle

```powershell
# Status: Dienst, letzter Tick, Watchdog, Autostart, Registrierung mit Hash
.\.venv\Scripts\python.exe tools\ops.py --status

# Maschinenlesbar
.\.venv\Scripts\python.exe tools\ops.py --status --json

# Vorflugprüfung
.\.venv\Scripts\python.exe tools\ops.py --doctor

# Einmal starten (ohne Watchdog)
.\.venv\Scripts\python.exe tools\ops.py --start

# Dienst und Watchdog beenden
.\.venv\Scripts\python.exe tools\ops.py --stop

# Autostart einrichten oder entfernen
.\.venv\Scripts\python.exe tools\ops.py --install-autostart
.\.venv\Scripts\python.exe tools\ops.py --remove-autostart

# Watchdog im Vordergrund (zum Beobachten)
.\.venv\Scripts\python.exe tools\watchdog.py --loop

# Verwaiste Sperrdatei entfernen (nur wenn der Dienst aus ist)
.\.venv\Scripts\python.exe tools\ops.py --clear-lock
```

## Status lesen

```
Spreadwerk 1.0.0 · 2026-12-12T22:40:43+00:00
Dienst: läuft · Port 8766
Antwort: Version 1.0.0 · PAPER_ONLY · seit 2026-12-12T22:39:57+00:00
Letzter Tick: 2026-12-12T22:40:36+00:00 (7.2 s alt)
Watchdog: läuft · Herzschlag 1.5 s
Autostart: eingerichtet · ...\Startup\Spreadwerk Dienst.cmd
Politik microtrade-z1 · Hash 2e2ed8f0…
Registriert 2026-12-12T22:39:22+00:00 · Lauf bis 2027-01-11T22:39:22+00:00 · 0/10 Politik-Trades · 72 Alttickets
Prüfung: unverändert
```

- **Letzter Tick älter als 120 s** heißt: der Motor hängt. Der Watchdog
  startet dann neu.
- **`Prüfung: unverändert`** heißt: die laufende `[microtrade]`-Konfiguration
  entspricht der Registrierung. Jede Änderung an einem Parameter macht den
  Lauf ungültig und wird dort angezeigt.
- **`Alttickets`** sind Positionen aus dem alten 1-€-Sammel-Loop. Sie werden
  geschlossen, zählen aber nicht als Trades der registrierten Politik.

## Health-Antwort

```json
{
  "app": "spreadwerk",
  "version": "1.0.0",
  "mode": "PAPER_ONLY",
  "paper_only": true,
  "order_permission": false,
  "data_dir": "...\\data",
  "demo": false,
  "started_at": "2026-12-12T22:39:57+00:00",
  "uptime_s": 46.2,
  "last_tick": "2026-12-12T22:40:36+00:00",
  "last_tick_age_s": 7.2,
  "database_ok": true,
  "disk_free_mb": 7278.7,
  "registration": {"id": "microtrade-z1", "verified": true, "hash": "2e2e…"}
}
```

## Nach einem Neustart des Rechners

1. Windows meldet den Benutzer an.
2. `Spreadwerk Dienst.cmd` startet den Watchdog ohne Fenster.
3. Der Watchdog entfernt eine verwaiste Sperrdatei, startet `app.py` und
   wartet auf `/api/health`.
4. Der Dienst startet den Mikrohandel, weil `[microtrade] autostart = true`.
5. Der gespeicherte Zustand (`data/microtrade-state.json`) bleibt erhalten:
   Kill-Sperre, offene Positionen, Zähler und Journal.

Ein Neustart hebt **keine** Sperre auf. Nach einem Notaus bleibt der Dienst
gesperrt, bis `MIKRO-NEUSTART` eingegeben wird.

## Wenn etwas klemmt

| Symptom | Prüfung | Lösung |
| --- | --- | --- |
| `Dienst: aus` | `data/ops/watchdog.log` | `tools/ops.py --start`; Ursache im Log |
| Health 200, Tick alt | `data/ops/heartbeat.json` | Watchdog neu starten; Dienst hängt |
| „Spreadwerk läuft bereits" | `tools/ops.py --status` | nur ein Prozess pro Datenordner |
| Port belegt | `tools/ops.py --doctor` | anderen Port starten oder fremden Prozess beenden |
| Registrierung „weicht ab" | `tools/ops.py --status --json` | Parameter zurückstellen oder neu registrieren (neuer Lauf) |
| Kein Autostart | `%APPDATA%\...\Startup` | `--install-autostart` erneut ausführen |

## Demo ohne Netz

```powershell
.\.venv\Scripts\python.exe app.py --demo
```

Der Demo-Modus nutzt `demo/`, feste Kurse und startet weder Modelle noch
Weltmärkte, Autopilot oder Forward-Refresh. Das Konto zeigt 100 € Guthaben,
null Trades und null Positionen. Das echte Ledger unter `data/` bleibt
unberührt.

## Grenzen

- Ein Prozess je Datenordner. Die Sperrdatei verhindert zwei Dienste.
- Windows-only für Autostart und Desktop-Fenster. Der Browserbetrieb läuft
  auch auf anderen Systemen.
- **24/7 heißt hier: ab der Windows-Anmeldung.** Der Autostart liegt im
  Startup-Ordner des Benutzers. Ohne angemeldete Sitzung startet Windows
  nichts. Für Betrieb ohne Anmeldung braucht es einen Dienst (Windows Service)
  oder einen Rechner, der dauerhaft angemeldet bleibt.
- Der Watchdog ersetzt kein Monitoring von außen. Für einen Server gehört
  zusätzlich ein Prozesswächter des Betriebssystems dazu.
- Alle Zahlen sind Papier. Es gibt keine Echtgeld-Freigabe.
