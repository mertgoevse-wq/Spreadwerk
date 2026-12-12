# Demo-Datenordner

Dieser Ordner gehört zum Befehl:

```powershell
.\.venv\Scripts\python.exe app.py --demo
```

Was der Demo-Modus tut:

- Er öffnet `http://127.0.0.1:8766/` mit einem **leeren Papierkonto**:
  100 € Startguthaben, null Trades, null Positionen.
- Er benutzt **feste, erfundene Kurse** aus `demo_mode.py`. Es gibt keine
  Netzverbindung, keine Börse und keinen Schlüssel.
- Er schreibt nur in diesen Ordner. Das echte Papierkonto unter `data/` bleibt
  unberührt.
- Er startet weder Weltmärkte noch Modelle, Autopilot oder Forward-Refresh.

Die Demo ist ein Rundgang durch die Oberfläche, keine Strategieevidenz.
Werte aus der Demo gehören in keinen Bericht über Handelsvorteile.

`app.py --demo` legt die Dateien beim ersten Start selbst an. Die SQLite-Dateien
sind absichtlich nicht eingecheckt.
