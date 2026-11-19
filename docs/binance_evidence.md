# Binance-Preisabstand im historischen Spreadwerk-Test

Am 1. November 2026 war Binance bei fünf EUR-Spotmärkten zeitweise deutlich günstiger als die Vergleichsbörsen. Der Abstand fällt in die Tage eines bestätigten Binance-Sicherheitsvorfalls mit ausgesetzten Auszahlungen. In einem separaten 25-€-Papiermodell blieb für einen vollständigen BTC-Zyklus unter günstigen Annahmen ein zusätzlicher Gewinn von **0,02804 €**. Ob sich nach Wiederauffüllung regelmäßig Gewinne erzielen lassen, bleibt offen.

## Was die 28.266 Beobachtungen messen

Der gespeicherte Bericht `data/research_report.json` vom 18. November um 22:27 UTC kalibrierte die Puffer am 1. August, 1. September und 1. Oktober 2026. Der gesamte Prüfzeitraum war der 1. November UTC. Von 56.369 Signalen waren 28.266 Preisabstände nach 250 ms und den angenommenen Handelskosten positiv. Alle positiven Signale kauften auf Binance. Derselbe Preisabstand kann bei mehreren Börsen und in aufeinanderfolgenden Sekunden gezählt werden.

Für Binance → Bitvavo war der BTC-EUR-Abstand in der Kalibrierung bei 0 von 29.606 verfügbaren Entscheidungszeitpunkten positiv. Der beste Wert lag bei −41,62 Basispunkten. Im Prüfzeitraum waren 5.927 verzögerte BTC-EUR-Kursabstände positiv, bis +91,33 Basispunkte. Das entspricht bei 12,50 € Einsatz pro Kauf rund 0,11 € aus einem Kauf und einem Verkauf, bevor die Ausgangsbestände wiederhergestellt werden.

| EUR-Markt | Binance → Bitvavo positiv, aus Orderbüchern rekonstruiert | Positiv mit direkten Bestkurs-Feeds beider Börsen |
| --- | ---: | ---: |
| BTC | 5.927 | 5.764 |
| ETH | 2.624 | 2.853 |
| SOL | 2.506 | 2.269 |
| XRP | 1.404 | 1.471 |
| LINK | 466 | 563 |
| **Summe** | **12.927** | **12.920** |

Die separate Auswertung liest Tardis-Archive mit einem eigenen CSV-Parser und kontrolliert Symbol, Börse, zeitliche Reihenfolge und ganzen UTC-Tag. Der vergleichbare Test mit direkten Bestkurs-Feeds verwendet denselben Zeitraster, dieselben Kosten und dieselben Puffer. Die nativen BTC-Bestkursdateien beider Börsen verwenden die protokollierte Empfangszeit als Zeitstempel. Der Replay begrenzt das Alter seit Empfang auf 500 ms. Zusätzliche Verzögerungen vor Empfang können dadurch unentdeckt bleiben. Als Kontrolle zum Binance → Coinbase-BTC-Ergebnis vom 1. November (3.741 positive Punkte) ergab der separat ausgewählte 1. Juli 0 positive Punkte aus 50.715 ausreichend großen Entscheidungskursen und höchstens −68,57 Basispunkte. Der Juli liegt vor dem Kalibrierungszeitraum. [Tardis-Archivformat](https://docs.tardis.dev/downloadable-csv-files), [Tardis-Quellfeeds und Zeitstempel](https://docs.tardis.dev/downloadable-csv-files/data-types)

## Was die Börsen selbst zeigen

Der Vergleich verwendet ausschließlich Ein-Minuten-Schlusskurse aus Minuten mit tatsächlichem Handel auf beiden Börsen. Der Preisabstand ist `10.000 × (Bitvavo-Schlusskurs / Binance-Schlusskurs − 1)`. Rund 45 Basispunkte entsprechen allein den modellierten Gebühren und der ungünstigen Preisabweichung für einen Kauf auf Binance und Verkauf auf Bitvavo. Schlusskurse können innerhalb einer Minute zu unterschiedlichen Zeitpunkten entstanden sein. Sie zeigen die Preisentwicklung, während der Bestkurs-Test die Kurse zu festen Zeitpunkten prüft. [Offizielle Binance-Handelsdaten](https://github.com/binance/binance-public-data), [Bitvavo-Kerzen](https://docs.bitvavo.com/docs/rest-api/get-candlestick-data/)

| BTC/EUR, Datum in UTC | Minuten mit Handel auf beiden Börsen | Mittlerer Abstand (Median, Basispunkte) | Minuten über 45 Basispunkten |
| --- | ---: | ---: | ---: |
| 1. Juli | 1.434 | +0,66 | 0 |
| 1. Oktober | 1.412 | +0,54 | 0 |
| 31. Oktober | 1.419 | +123,92 | 1.419 |
| 1. November | 1.423 | +72,31 | 1.263 |
| 2. November | 1.380 | −0,62 | 0 |
| 3. November | 1.388 | −0,30 | 0 |
| 5. November | 1.372 | +0,22 | 0 |
| 17. November | 1.421 | +0,35 | 0 |

Am 1. November lagen die Median-Abstände bei ETH, SOL und XRP ebenfalls zwischen 68,66 und 71,53 Basispunkten. Bei LINK lag der Median bei 48,27 Basispunkten aus lediglich 41 gemeinsamen Handelsminuten. Bei den verzögerten positiven BTC-Kursen lag der über Binance-Preise für BTC/USDC und EUR/USDC berechnete BTC/EUR-Mittelkurs im Median 0,47 Basispunkte über dem direkten Binance-BTC/EUR-Kurs (981 zeitlich passende Beobachtungen). Die analoge USDT-Rechnung liefert 0,47 Basispunkte bei 1.442 Beobachtungen. Der Abschlag taucht damit sowohl in direkten als auch in den über Stablecoins umgerechneten Binance-Preisen auf.

Binance bestätigte einen Sicherheitsvorfall am 29. Oktober gegen 20:05 UTC und setzte Auszahlungen vorübergehend aus. Die korrigierte Mitteilung gibt an, dass Einzahlungen weiterliefen. Laut Binance begann die stufenweise Wiederaufnahme der Auszahlungen am 1. November um 06:00 UTC. Die über mehrere Märkte sichtbare und bis zum 2. November weitgehend verschwundene Preisdifferenz passt zeitlich zu den Auszahlungsbeschränkungen. Aus diesen Daten lässt sich die genaue Ursache des Preisabstands und der Zeitpunkt für einzelne BTC- oder EUR-Auszahlungswege nicht bestimmen. [Binance zum Zeitpunkt des Vorfalls](https://www.binance.com/en/square/post/382966351297065), [Korrigierte Binance-Mitteilung zu Auszahlungen und Einzahlungen](https://www.binance.com/en/square/post/382724543277754), [Binance zur Wiederaufnahme](https://www.binance.com/en/square/post/383631800715568)

Als aktuelle Stichprobe am 18. November gegen 22:38 UTC stand Binance BTC/EUR im Verkauf bei 57.002,17 € (Briefkurs) und Bitvavo im Ankauf bei 57.002,00 € (Geldkurs), rund −44,95 Basispunkte nach den Modellkosten. Die HTTP-Zeitangaben waren aktuell. Die Antworten trafen knapp 0,85 Sekunden auseinander ein. Der Binance-REST-Bestkurs enthielt keinen Zeitstempel des Buchs. Diese Stichprobe ergänzt die historischen Tagesdaten. [Binance-Spot-Marktdaten](https://developers.binance.com/en/docs/catalog/core-trading-spot-trading/api/rest-api/market), [Bitvavo-Orderbuch](https://docs.bitvavo.com/docs/rest-api/get-order-book/)

## Was ein 25-€-Zyklus behalten hätte

Der Kauf auf Binance und Verkauf auf Bitvavo verbraucht EUR auf Binance und Coin-Bestand auf Bitvavo. Ein zweiter gleichgerichteter Handel braucht dort weiteres Guthaben. Zur Wiederherstellung des ursprünglichen Bestands braucht es einen späteren Handel in Gegenrichtung oder tatsächliche Transfers von Coin und EUR. Am 1. November hatte keine der fünf geprüften Bitvavo→Binance-Rückrichtungen für sich einen positiven Preisabstand nach Handelskosten. Ein Ganztageszyklus kann trotzdem positiv sein, wenn der spätere Verlust der Rückrichtung kleiner bleibt als der zuerst erfasste Preisabstand.

Das chronologische BTC-Papierbeispiel begann mit je 12,50 € Bargeld. Es kaufte zuerst 0,00017 BTC auf Bitvavo zu modellierten Gesamtkosten von 11,83801 €. Beide Handelsrichtungen prüften dieselbe Stückzahl nach 250 ms erneut gegen verfügbare Mengen, Kontostände und die heute beobachteten Größenlimits. Beide Märkte meldeten 5 € Mindestgegenwert. Binance meldete für `LOT_SIZE` einen Schritt von 0,00001 BTC, Bitvavo 0,00008493 BTC Mindestmenge und acht Nachkommastellen. Der Kauf wurde ab dem ersten bestätigten Preisabstand mit einem Entscheidungspuffer von 2 Basispunkten modelliert. Der Rückhandel benötigte den festgelegten Nettogewinn sowohl bei der Entscheidung als auch bei der 250-ms-Prüfung. Gebühren betrugen 0,10 % auf Binance und 0,25 % auf Bitvavo, jeweils mit 0,05 % Preisabschlag pro Seite. Das Modell setzt gemeinsame Ausführungen und in EUR verrechnete Gebühren voraus. Binance berechnet Gebühren standardmäßig im erhaltenen Asset. Historische Orderfilter, tatsächliche Kontogebühren, individuelle Handelsberechtigungen und die Verfügbarkeit externer Auszahlungen wurden nicht geprüft. [Binance-Mengen- und Gegenwertfilter](https://developers.binance.com/en/docs/products/spot/filters), [Bitvavo-Marktmindestgrößen](https://docs.bitvavo.com/docs/rest-api/get-markets/), [Binance-Gebührenberechnung](https://www.binance.com/en-TR/support/faq/detail/e85d6e703b874674840122196b89780a), [Bitvavo-Gebühren](https://bitvavo.com/en/fees)

| Mindestgewinn für den gesamten Zyklus | Geschlossene Zyklen | Mehrerlös gegenüber BTC-Bestand ohne Arbitrage |
| --- | ---: | ---: |
| 0,01 € | 1 | 0,01706 € |
| 0,025 € | 1 | 0,02804 € |
| 0,05 € | 0 | 0 € realisiert, Bestand blieb auf Binance |
| 0,10 € | 0 | 0 € realisiert, Bestand blieb auf Binance |

Beim Ziel von 0,025 € öffnete der Zyklus um 00:00:30,250 UTC und schloss um 22:44:48,250 UTC. Eine hypothetische Liquidation des ursprünglichen BTC-Bestands zu einem späten Geldkurs ergibt 25,08078 € Kontowert. Davon wären 25,05274 € auch allein durch den ursprünglich gekauften BTC-Bestand entstanden. Der zusätzliche modellierte Zyklusgewinn beträgt 0,02804 €. Das Beispiel nutzt Käufe und Verkäufe auf beiden Börsen ohne Transfers. Es kann keine Auszahlung bestätigen. Im Standardprofil des Dashboards liegt das Startguthaben bei Kraken und Coinbase. Das Beispiel veränderte weder den laufenden Papierhandel noch seine Kontostände.

## Nachprüfen

- Für die reproduzierten BTC/EUR-Orderbuchdaten vom 1. November lauten die SHA-256-Werte der komprimierten Dateien `1fe91673e7bbfd5d9bfafd867bbf0cc12db81da7c9918dc2c9ebefa7c9975c62` für Binance und `805bf23e92ad19b3cd5ed3c25c4d358797717f0641b22b05e0a844f3dd68e6ad` für Bitvavo. Die SHA-256-Werte der nativen Bestkurs-Dateien lauten `c2ac2489b3d649919c3d5c5491563091bfbee6ca6efabfa1ccb3f760e5ee0525` und `32928b71bdb600fad7644735fec2d406163b48da3f68d9713584089ff7141683`. Die CSV-Dateien werden in Empfangsreihenfolge bis zum Dateiende gelesen. Damit wird auch die gzip-Prüfsumme kontrolliert. Die Prüfläufe entfernten danach ihre temporären Archive. [Binance-Orderbucharchiv](https://datasets.tardis.dev/v1/binance/quotes/2026/11/01/BTCEUR.csv.gz), [Bitvavo-Orderbucharchiv](https://datasets.tardis.dev/v1/bitvavo/quotes/2026/11/01/BTC-EUR.csv.gz), [Nativer Binance-Bestkurs](https://datasets.tardis.dev/v1/binance/book_ticker/2026/11/01/BTCEUR.csv.gz), [Nativer Bitvavo-Bestkurs](https://datasets.tardis.dev/v1/bitvavo/book_ticker/2026/11/01/BTC-EUR.csv.gz)
- Replay pro UTC-Sekunde mit dem zuletzt empfangenen Buch, höchstens 500 ms alt. Stückzahl bei der Entscheidung aus 12,50 € geteilt durch den Briefkurs einschließlich Gebühren und modellierter Preisabweichung ermitteln. Beide Seiten brauchen zu diesem Zeitpunkt und bei der zweiten Prüfung eine ausreichende sichtbare Menge. Bei der Entscheidung muss der Nettoabstand über dem kalibrierten Puffer liegen (BTC und ETH 2,0, SOL 2,3, XRP 2,2, LINK 6,7 Basispunkte). Bei der 250-ms-Prüfung wird ein Nettoabstand über null gezählt. Beispiel um 00:00:01,250 UTC mit Binance-Briefkurs 68.555,52 € und Bitvavo-Geldkurs 69.426,00 €. Nach Gebühren und Preisabweichung bleiben +81,48 Basispunkte.
- Für die Schlusskurstabelle die Binance-ZIP-Datei mit der veröffentlichten SHA-256-Datei abgleichen und mit den Bitvavo-Daten über UTC-Minuten zusammenführen. Binance-Archivtitel entsprechen `<SYMBOL>-1m-<JJJJ-MM-TT>.zip`. Positive Volumina auf beiden Seiten verlangen, dann die letzten Handelspreise pro gemeinsamer Minute vergleichen. [Binance BTC/EUR ZIP für den 1. November](https://data.binance.vision/data/spot/daily/klines/BTCEUR/1m/BTCEUR-1m-2026-11-01.zip), [Binance SHA-256](https://data.binance.vision/data/spot/daily/klines/BTCEUR/1m/BTCEUR-1m-2026-11-01.zip.CHECKSUM), [Bitvavo BTC/EUR für denselben Tag](https://api.bitvavo.com/v2/BTC-EUR/candles?interval=1m&start=1793491200000&end=1793577600000&limit=1440)
