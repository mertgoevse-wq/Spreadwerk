# Changelog

Alle sichtbaren Änderungen. Format: [Keep a Changelog](https://keepachangelog.com/de/1.1.0/),
Versionen nach [Semantic Versioning](https://semver.org/lang/de/).

## [1.0.0] · 2026-12-12

Erste Release-Hülle für "Spreadwerk Paper". Der Modus bleibt `PAPER_ONLY`;
es gibt keinen Broker-Schlüssel und keinen Orderpfad.

### Hinzugefügt

- `version.py` als einzige Versionsquelle. `GET /api/health` liefert Version,
  Datenordner, Startzeit, Laufzeit, letzten Tick, Demo-Kennzeichnung,
  Datenbankstatus, freien Speicher und die Vorab-Registrierung.
- `service_ops.py` mit Dienstprüfung, Watchdog, Autostart und Status
  (`tools/ops.py` als Kommandozeile). Der Watchdog
  startet den Dienst nach einem Absturz neu, erkennt einen eingefrorenen
  Prozess am Herzschlag und begrenzt Neustarts auf 20 pro Stunde.
- `heartbeat.py`: `data/ops/heartbeat.json` alle 10 Sekunden, damit "Prozess
  lebt" und "Prozess rechnet" unterscheidbar sind.
- `preregistration.py`: einmalige Vorab-Registrierung der Mikro-Politik mit
  SHA-256 über das kanonische Dokument und Abgleich gegen `config.toml`.
- `app.py --demo`: Offline-Demo mit festen Kursen, eigenem Datenordner
  `demo/`, 100 € Startguthaben, null Trades und null Positionen.
- `POST /api/paper-live {"action":"flatten","confirm":"GLATTSTELLEN"}`:
  glattet das Papierkonto zu frischen Bid-Kursen, ohne Historie zu ändern.
- `LICENSE`, `NOTICE`, `CHANGELOG.md`, CI-Workflow, `install.ps1`,
  `uninstall.ps1`, `Install-Spreadwerk.cmd`.
- Dokumentation: `docs/OPERATIONS.md` (Betrieb), `docs/PREREGISTRATION_MICROTRADE.md`
  (Politik), `docs/IMPROVEMENTS_2026-12-12.md` (50 Verbesserungen).

### Geändert

- `/api/health` ist jetzt der vollständige Status statt eines Zweifeld-Objekts.
  `app` und `mode` bleiben unverändert, damit bestehende Prüfungen weiter
  funktionieren.
- `[microtrade] autostart = true`: der Dienst startet die registrierte Politik
  beim Hochfahren.
- Papier-Loop, Weltmärkte, Modelle, Autopilot und Forward-Refresh starten im
  Demo-Modus nicht. Damit öffnet die Demo keine Netzverbindung.

### Sicherheit

- Weiterhin nur `127.0.0.1`, Host-Prüfung, `no-store`, `nosniff`,
  `no-referrer` und eine restriktive Content-Security-Policy.
- Keine Telemetrie, keine Schlüssel, keine Live-Order.
