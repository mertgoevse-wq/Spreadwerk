# Spreadwerk

Spreadwerk läuft lokal unter Windows. Das Dashboard ermittelt native EUR-Spotmärkte auf Kraken, Coinbase, Bitstamp, Bitvavo und Binance. Alle fünf Anbindungen können zeitgestempelte Orderbücher liefern. Binance und Bitvavo liefern solche Bücher für BTC, ETH, SOL, XRP und LINK. Weitere Paare und fehlende frische Bücher werden dort separat als Referenzkurse angezeigt. Das Paper-Konto startet mit 25 € virtuellem Guthaben.

## Start

1. Doppelklicke auf `Spreadwerk.cmd`. Spreadwerk öffnet ein eigenes Windows-Fenster.
2. Wähle **Papierhandel starten**. Der Kursfeed und die Analyse laufen auch bei pausierter Simulation.
3. Unter **Analyse** startet **Selbstoptimierung starten** die historische Kalibrierung, die Spielgeld-Simulation und bei eingerichteter KI auch die Analyse. Unter **KI-Anbieter** kannst du Verbindungen verwalten.

Der Starter verwendet Python ab 3.11 und die Microsoft Edge WebView2 Runtime. Beim ersten Start richtet er die Desktop-Bibliotheken in `.venv` ein. Wenn das Fenster den lokalen Dienst gestartet hat, beendet das Schließen des Fensters auch diesen Dienst. Ein zuvor unabhängig gestarteter Dienst läuft weiter. Guthaben und KI-Profile bleiben im Datenordner erhalten.

Für die Browser-Ansicht starte `./Spreadwerk.cmd --browser` oder `python app.py --open`. Wenn der Browser-Modus einen Dienst gestartet hat, beendet **Strg+C** im Startfenster diesen Dienst.

## Was die 25 € abdecken

Zu Beginn liegen je 12,50 € auf Kraken und Coinbase bereit. Die Simulation baut auf Coinbase einmalig einen virtuellen BTC-Bestand aus dem dortigen Guthaben auf. Anschließend kann sie bei ausreichenden EUR- und Coin-Beständen kaufen und verkaufen. Käufe und Verkäufe verwenden die besten sichtbaren Brief- und Geldkurse, die angezeigten Mengen und die Mindestgrößen. Eine simulierte Ausführung benötigt eine zweite frische Kursbestätigung. Die weiteren Börsen dienen der Beobachtung und, soweit historische Daten verfügbar sind, der Kalibrierung.

Die Standardeinstellungen rechnen mit 0,80 % Kraken-Takergebühr, 0,60 % Coinbase-Exchange-Takergebühr, 0,05 % ungünstiger Preisabweichung pro Seite und einem zusätzlichen Nettopuffer. Die Preisdaten verfallen nach vier Sekunden. Eine angezeigte Kursdifferenz kann daher verworfen werden. Gebühren und Startmarkt stehen in `config.toml`. Der Startmarkt gilt beim erstmaligen Aufbau des Bestands. Guthaben und Paper-Abschlüsse bleiben in `data/paper.db` erhalten. [Kraken Pro Gebühren](https://www.kraken.com/pro/fees), [Coinbase Exchange Gebühren](https://help.coinbase.com/en/exchange/trading-and-funding/exchange-fees)

Ein Paper-Abschluss modelliert beide Seiten gemeinsam. Reale Börsen können eine Seite ablehnen, verzögern oder nur teilweise ausführen. Spreadwerk verwendet ausschließlich öffentliche Börsendaten und enthält keine Schnittstelle zum Platzieren von Echtgeldorders.

## Historie und Live-Kalibrierung

Der Schnelllauf plant die jüngsten vier öffentlichen Archivtage für fünf Kernpaare. Der erweiterte Modus plant bis zu 24 Monatsarchive für bis zu zwölf geeignete Paare. **Alle passenden EUR-Monatsarchive** plant sämtliche von den Metadaten bestätigten Paare aus den fünf angeschlossenen Börsen innerhalb der letzten zehn Jahre, sofern mindestens zwei Archive je Paar und Tag vorliegen. Diese Auswahl kann sehr lange laufen und lässt sich im Dashboard abbrechen. Öffentlich verfügbare Archive decken jeweils den Monatsersten ab. Der Fortschritt zeigt abgearbeitete Markt-Tage, gelesene Updates und ausstehende Daten.

Spreadwerk lernt den Preispuffer aus den früheren Tagen und prüft ihn auf dem letzten Tag. Die Wiedergabe prüft Volumen und Kurse nach 250 ms und ermittelt theoretische Signale. Die laufende Live-Kalibrierung misst aktuelle Kursbewegungen separat. Der Zeitplan stößt für neue Monatsarchive einen Schnelllauf an, solange Spreadwerk geöffnet ist. [Historische Datenquelle](https://docs.tardis.dev/downloadable-csv-files/overview)

Heruntergeladene Roharchive landen in einem eigenen temporären Ordner. Spreadwerk entfernt die Dateien nach der Verarbeitung und prüft, wie viele verbleiben. Beim nächsten Start räumt es erkannte Reste eines unterbrochenen Laufs auf. Der abgeleitete Bericht `data/research_report.json` enthält die Löschprüfung. Eigene Originalarchive bleiben am angegebenen Speicherort erhalten.

Für mehr Abdeckung unterstützt die Forschung Tardis-kompatible, komprimierte CSV-Dateien unter `data/historical_quotes/JJJJ-MM-TT/<börse>-COIN-EUR.csv.gz`. Die Live-Kalibrierung kann den Sicherheitspuffer je Route während des Betriebs erhöhen. Ihr rollendes Fenster wird bei jedem App-Neustart neu aufgebaut.

## Separates Live-Prüfkonto

Unter **Live-Prüfkonto** lässt sich eine feste BTC/EUR-Prüfung zwischen Binance und Bitvavo starten. Sie hat eigene 25 € Spielgeld und ein eigenes Orderjournal. Jede Seite braucht ein aktuelles Orderbuch mit Börsenzeitstempel. Die Prüfung berücksichtigt Mindestordervolumen, zwei Taker-Gebühren, modellierte Preisabweichung und den vorhandenen Bestand. Ein abgeschlossener Umlauf verlangt, dass der BTC-Bestand wieder am Ausgangsort liegt. Der passive Vergleich bewertet denselben Startbestand an der ursprünglichen Börse. Der Bericht zeigt dadurch separat, wie sich der Kontowert durch Kursbewegungen und durch die simulierte Handelsroute entwickelt. [Binance Spot-Gebühren](https://www.binance.com/en/fee/trading) · [Bitvavo Gebühren](https://bitvavo.com/de/fees)

## KI verbinden

Wähle unter **KI-Anbieter** eine Vorlage, gib bei Bedarf den API-Schlüssel ein und klicke **Modelle abrufen**. **Anzeigen** macht die aktuelle Eingabe sichtbar. Windows schützt gespeicherte Schlüssel im Benutzerkonto. Zum Wechsel des Modells wählst du dieselbe Verbindung aus und speicherst erneut.

| Anbieter | Einrichtung |
| --- | --- |
| Groq | API-Schlüssel eingeben. `openai/gpt-oss-20b` nutzt bei Groq niedrigen Reasoning-Aufwand. Free-Kontingente hängen vom Konto ab. |
| NVIDIA NIM | Der Modellkatalog ist öffentlich. Analysen benötigen einen NVIDIA-API-Schlüssel. |
| BluesMinds | API-Schlüssel eingeben. Die Modellauswahl filtert auf Nemotron. |
| OmniRoute | `http://localhost:20128/v1`. Schlüssel eintragen, falls das lokale Gateway einen verlangt. |
| Kilo AI Gateway | Modelle mit veröffentlichtem Nullpreis oder Gratis-Kennung sind markiert. `kilo-auto/free` kann ohne Schlüssel verwendet werden. |
| Ollama | `http://localhost:11434/v1`. `qwen3:4b-instruct` ist eine kompakte Alternative für kurze Analysen. |
| Bionic und LM Studio | Lokalen API-Server aktivieren und die angezeigte `/v1`-Adresse verwenden. Auf dem Latitude 5530 wurde das quantisierte Nemotron 3 Nano 4B mit 2.048 Kontexttokens auf der CPU geprüft. |
| Eigener Anbieter | Basisadresse einer OpenAI-kompatiblen API angeben. HTTP ist für lokale Endpunkte möglich. |

Die KI erhält kompakte Kennzahlen und kann im Automatikmodus eine zulässige Spielgeldroute priorisieren oder bei einem anhaltenden Ausfall pausieren. Der Motor prüft jede Route erneut bei der Ausführung. Die Historienauswertung kalibriert die Handelsregeln. Dabei bleiben die Modellgewichte des KI-Anbieters unverändert. [Groq Modelle](https://console.groq.com/docs/models), [Kilo Gateway](https://kilo.ai/docs/gateway/models-and-providers), [Ollama Qwen3](https://ollama.com/library/qwen3), [Bionic API](https://lmstudio.ai/blog/muse-glimmer)

Tests lassen sich mit `python -m unittest discover -s tests -v` ausführen.

Die neuen CPU-Modelle, die lokale API und die [Browservorschau](http://127.0.0.1:8766/#strategy) sind im [Modelllabor](docs/ML_LAB.md) beschrieben.
