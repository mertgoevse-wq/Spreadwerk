# Historische Orderbuchprüfung

`orderbook_lab.py` prüft das CPU-Modell mit dem öffentlichen Tagesarchiv für BTC/EUR auf Binance Spot. Der Standardlauf nutzt den 1. Juli 2026 in UTC. Die Quelle liefert den jeweils besten Geld- und Briefkurs mit den zugehörigen sichtbaren Mengen. [Tardis, Binance Spot](https://docs.tardis.dev/historical-data-details/binance) · [Tardis, Quotes-Schema](https://docs.tardis.dev/downloadable-csv-files/data-types#quotes)

```powershell
& .\.venv-ml\Scripts\python.exe -u .\orderbook_lab.py
```

Die Minuten werden anhand der Empfangszeit im Archiv gebildet. Eröffnung, Hoch, Tief und Schluss verwenden den Mittelpunkt der beiden Kursseiten. Die beiden Orderbuchmerkmale verwenden pro Minute den Mittelwert der Spreads und des Mengenungleichgewichts. Die Anzahl gültiger Kursaktualisierungen dient als Aktivitätsmaß. Das Modell nutzt den längsten Abschnitt mit durchgehend beobachteten Minuten. Fehlende Minuten bleiben Lücken.

Der Bericht liegt unter `data/models/crypto_orderbook_1m.json`. Er enthält die Quelle, die dokumentierte Löschprüfung, den Modell-Dateinamen und die Ergebnisse aller zeitlichen Prüffenster. Das komprimierte Roharchiv liegt während der Aggregation im vorhandenen temporären Arbeitsbereich. Der Lauf prüft seine Löschung vor der Modellanpassung.

## Beobachteter Lauf

Der öffentliche Tag lieferte 267.252 gültige Kursaktualisierungen für alle 1.440 Minuten. 1.410 Beispiele mit Orderbuchmerkmalen gingen in die zeitliche Auswertung ein. Jedes der drei Prüffenster hatte 235 Testbeispiele. Die Basiskosten ergaben Modell-Endwerte von 25,19 €, 25,00 € und 25,00 €. Im ersten Fenster wurde eine Position eröffnet und am Ende bewertet. Kein Fenster enthielt einen vollständig abgeschlossenen Umlauf. Der Bericht weist `qualified=false` aus. Ein Roharchiv wurde angelegt und gelöscht. Die Löschprüfung fand null verbleibende Roharchive.

Die Stichprobe umfasst einen Börsentag. Die Ausführung ist eine Simulation zum Mittelpunkt des nächsten Balkens mit modellierten Kosten und den beim Lauf veröffentlichten Binance-Mindestwerten. Der Lauf dient der Forschung und erzeugt keine Order.
