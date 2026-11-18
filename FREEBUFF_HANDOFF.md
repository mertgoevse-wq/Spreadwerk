# Spreadwerk an Freebuff übergeben

Arbeitsordner `C:\Users\Win11 Pro\Documents\ChatGPT\Tradingbot`.

Lies zuerst diese Datei und `README.md`. Starte mit `python -m unittest discover -s tests -q` und prüfe den laufenden Dienst über `http://127.0.0.1:8765/api/state`. Arbeite ausschließlich mit öffentlichen Marktdaten und Spielgeld. Das bestehende Konto in `data/paper.db` und die Windows-verschlüsselten Provider-Profile bleiben erhalten.

## Ausgangslage am 18. November 2026

- Dashboard und Spielgeldkonto laufen. Kraken ↔ Coinbase hat beim letzten Check null Paper-Abschlüsse.
- `data/research_report.json` enthält 40.216.162 Kursupdates aus dem Archivlauf. 90 temporäre Roharchive wurden entfernt. Der Bericht prüfte zeitlich abgetrennt den 1. November 2026.
- Die 28.266 positiven historischen Preisprüfungen lagen ausschließlich auf Routen mit Binance als Kaufbörse. Das sind wiederholte Preisbeobachtungen auf einem Kalendertag. Der Bericht modelliert keine Portfolio-Umläufe oder Wiederauffüllung.
- Die kommende Untersuchung hält Binance/Bitvavo getrennt vom bisherigen Kraken/Coinbase-Konto. Prüfe zuerst synchronisierte Kurse, danach Verkauf und Wiederaufbau des Bestands mit Gebühren und Mindestordern.

## Stand der Übergabe

- `market.py` hält ausgewählte Binance-EUR-Bücher mit öffentlichen sequenzierten Tiefenupdates aktuell. `bitvavo_market.py` nutzt zeitgestempelte Depth-1-Snapshots für dieselben fünf Kernpaare. Referenzkurse bleiben getrennt und zählen im Paper-Motor nicht.
- `qualification.py` und **Live-Prüfkonto** enthalten einen separaten, auf BTC/EUR Binance ↔ Bitvavo festgelegten Versuch. Er persistiert in `data/qualification-v1.db`. Das bestehende Konto in `data/paper.db` behält Kraken/Coinbase. Die API-Antwort `qualification` zeigt synchronisierte Kursabschnitte, beste Nettomargen, Ausführungen, vollständige Umläufe und die Differenz zum passiven Halten desselben Startbestands.
- Die Gegenprüfung findet ein zeitlich begrenztes Binance-Preisgefälle Ende Oktober und am 1. November 2026. Ein günstiges historisches Bestandsmodell erreichte bei 25 € Startkapital einen Umlauf mit rund 0,028 € Mehrertrag gegenüber passivem Halten. Ausführungen sind modelliert, und die Preisabweichung fiel in ein öffentlich dokumentiertes Störungsfenster. Die 28.266 historischen Kursbeobachtungen sind keine Umläufe.
- Beim ersten bestätigten Live-Abgleich lagen 29 zeitnahe BTC-Kurspaare vor, der virtuelle Startbestand war aufgebaut. Die besten Nettomargen lagen in beiden Richtungen bei ungefähr −44 Basispunkten. Zu diesem Zeitpunkt gab es null Abschlüsse und null Umläufe. Das Prüfkonto bleibt aktiv.
- Der Stand wurde beim angezeigten **5 % Restkontingent** gesichert. Der laufende Dienst verwendet bereits beide neuen Feeds. Ein späterer Neustart lädt zusätzlich die abschließende Binance-Komprimierung und das sofortige Verwerfen der Kurse beim Socket-Ende.

## Weiterarbeiten

1. `python -m unittest discover -s tests -q` ausführen. Im [Live-Prüfkonto](http://127.0.0.1:8765/#qualification) zuerst prüfen, ob beide Bücher aktuell sind und der Messzähler steigt.
2. Den laufenden BTC/EUR-Versuch beobachten. Für spätere Änderungen an Gebühren, Signallogik, Sicherheitsmargen oder Rückführung mit einer neuen Versuchsversion starten. Gegenwärtig muss auch die Rückroute ihre eigene Nettogrenze einhalten.
3. Eine begrenzte Bestandsrückführung mit positiver **gesamter** Zyklusmarge kann separat untersucht werden. Historische Bereitschaft zur Bestandsrückführung und Ausfälle der Ein- oder Auszahlung sind ausdrücklich zu dokumentieren. Neue Kandidaten auf getrennten Zeitfenstern und im tatsächlich beobachteten Live-Paper testen.
4. Windows-Providerprofile, `config.local.toml`, Paper-DBs und Berichte liegen lokal unter ignorierten Pfaden. Für eine Übergabe nur Quellcode und diese Anleitung teilen. Vor einem Neustart sicherstellen, dass gerade kein Archivlauf arbeitet.
