# Strategie-Schwarm

Im **KI-Labor → Strategie-Schwarm → Schwarm starten** plant ein Klick 300.000 Markt-und-Parameter-Kombinationen über die entdeckten EUR-Spotpaare mit aktuellen Ausführungsregeln ein. Windows-Desktop und Browser teilen den Fortschritt. Bei einem laufenden Archiv- oder Modelllauf wartet der Schwarm. **Schwarm anhalten** bricht nur diesen Auftrag ab. Ein unterbrochener Prozess nimmt den Auftrag mit den bereits gespeicherten Marktergebnissen wieder auf.

## Quellen und Datenaufbewahrung

| Quelle | Historische Daten für den Schwarm |
| --- | --- |
| Binance | Monats- und Tagesarchive für native EUR-Spotpaare, mit vom Anbieter veröffentlichten SHA‑256-Prüfsummen. Inaktive Paare bleiben im Quellenbericht, wenn aktuelle Handelsregeln fehlen. [Binance Public Data](https://github.com/binance/binance-public-data) |
| Bitvavo | Öffentliche Tageskerzen in begrenzten Zeitfenstern ab einem Startpunkt im Gründungsjahr 2018. Der Bericht nennt den ersten tatsächlich zurückgegebenen Handelstag und die Hashes der Antworten. [Bitvavo Candles](https://docs.bitvavo.com/docs/rest-api/get-candlestick-data/) |
| Bitstamp | Öffentliche Tageskerzen in Zeitfenstern mit maximal 1.000 Einträgen. Börsenregeln für den Mindestbetrag in EUR und Mengenpräzision gelten mit dem Abrufdatum. [Bitstamp API](https://www.bitstamp.net/api/) |
| Coinbase Exchange | Öffentliche UTC-Tageskerzen in Zeitfenstern mit maximal 299 Tagen ab Eröffnung der Börse 2015. Mindestbetrag und Menge richten sich nach den am Abrufdatum veröffentlichten EUR-Produktregeln. [Coinbase Exchange Candles](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles) · [Coinbase Trading Rules](https://www.coinbase.com/legal/trading_rules) |
| Kraken | Im Live-Katalog und im bestehenden ML-Labor vertreten. API-Tageskerzen sind auf die letzten 720 begrenzt. Das separate mehrteilige historische Kraken-Archiv ist für den Schwarm noch nicht angeschlossen. [Kraken OHLC](https://docs.kraken.com/api-reference/market-data/get-ohlc-data) |

Der Bericht weist fehlende Märkte, Zeiträume ohne Kerzen und Quellfehler aus. Bei internen Lücken geht das längste zusammenhängende Intervall in die Simulation ein. Der Rest wird als ausgeschlossen gezählt. Die heutigen Mindestordergrößen und Mengenregeln sind Annahmen für ältere Zeiträume.

ZIPs, Antworten und Kerzen werden jeweils für einen Markt im RAM verarbeitet. `data/swarm/ledger.db` enthält nur den Auftrag, die Herkunftsnachweise und abgeleitete Kennzahlen. Identische normalisierte Kerzen, Regeln und Suchbudgets verwenden bereits berechnete Ergebnisse erneut. Pro Markt werden Abschlusstestfenster vor ihrer Auswertung dauerhaft reserviert, auch wenn der Prozess danach abbricht. Für einen neuen Abschlusstest nach einem bereits verbrauchten Fenster müssen mindestens 32 spätere Tageskerzen vorliegen. Überlappende Zeiträume verschiedener Börsen sind korrelierte Beobachtungen.

## So wird geprüft

1. Momentum, Mean Reversion, Breakout, ein ATR-basiertes Spot-Grid mit arithmetischem oder geometrischem Abstand sowie `atr_trend` (SMA-Regimefilter + Donchian-Breakout + kausale Volatilitätskappung + ATR-Trailing-Stop) durchlaufen eine vektorisierte Vorauswahl auf Trainingskerzen (`RECIPE = "spot-daily-swarm-v4"`). Die Vorauswahl belegt Kandidaten oberhalb der Drawdown-Schwelle (`11 %`) mit einem Malus. Das Grid lässt Einstiege nur oberhalb der geschätzten Kosten beider Orderseiten zu. Es simuliert eine Tranche am nächsten beobachteten Open. Ruhende Limitorders, Teilfüllungen und Ausführung innerhalb einer Kerze sind nicht modelliert. [Auswertung der Video-Untertitel](VIDEO_BPn8QK7epbs.md)
2. Finalisten durchlaufen getrennte Episoden mit je 25, 100, 1.000 und 25.000 € Spielgeld. Die Auswahl basiert auf dem Validierungsfenster bei 25.000 €. Soweit umsetzbar erhält jede Familie einen Platz. Der Simulator rundet auf handelbare Mengen, berücksichtigt 80 Basispunkte Gebühr und 5 Basispunkte Slippage je Seite und setzt Positionslimit, Schlusskurs-Stop und Drawdown-Limit ein. Die Gebühren sind konstante Simulationsannahmen.
3. Erst nach eingefrorener Auswahl folgt der spätere Abschlusstest. Die Vergleichswerte sind EUR-Cash, passives Halten und ein fester 20/80-Trend. Ein Bestehen setzt kumulierte realisierte Gewinne und einen Vorsprung vor allen drei Vergleichswerten mit geschlossenem Umlauf in allen drei Abschnitten voraus. Der Bericht dokumentiert offene Positionen getrennt vom realisierten Ergebnis. Der Schwarm arbeitet lokal mit NumPy und ruft keine KI-Provider auf.

Der Schwarm schreibt ausschließlich Forschungsergebnisse. Paper-Konto, laufende Orderbuchauswertung und Echtzeit-Modelltraining haben ihre eigenen Daten und Lebenszyklen.

## Gemessene Probeläufe am 19. November 2026

| Datensatz | Börsen | Gelesene Tageskerzen | Vorauswahl | Genau geprüft | Abschlusstest | Bei 25 € bestanden |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BTC/EUR, erste Auswahlversion | 2 | 5.325 | 300.000 | 64 | 8 | 0 |
| ETH/EUR, aktuelle Auswahlversion | 4 | 12.172 | 300.000 | 128 | 16 | 0 |

Die ETH/EUR-Kerzen reichen insgesamt vom 23. Mai 2017 bis zum 18. November 2026. Wegen Lücken gingen vier Coinbase-Kerzen nicht ins Replay ein. Der Lauf dauerte 2 Minuten und 8 Sekunden. Zwei ATR-Grid-Varianten kamen bis in den Abschlusstest. Der höchste Endwert aus 25 € war 30,09 € für ein Bitvavo-Breakout. Die feste Trendregel lag im selben Zeitraum bei 30,25 €. Das Breakout verlor zudem im Trainingsabschnitt. Beide Tests zusammen liefern keinen Kandidaten für die Weitergabe an eine Paper-Vorwärtsprüfung. Beide Läufe nutzten null KI-Provider-Aufrufe.

## Zugriff

- `GET /api/swarm` zeigt den letzten Lauf mit Abdeckung und Zählern. `GET /api/swarm?run=<ID>&market=Binance:BTCEUR` liefert den Replay-Bericht zu einem Paar.
- `POST /api/swarm` mit `X-Bot-Request: 1` und `{"action":"start"}` plant den Standardlauf ein. Optional begrenzen `candidate_budget` (1–424800), `symbols` (`["BTCEUR"]`) und ein Paar UTC-Datumsgrenzen `start` und `end` den Umfang. Das Enddatum ist exklusiv. `{"action":"cancel"}` bricht ab.
- OpenClaw, Claude Desktop und andere MCP-Clients lesen `swarm_status`. `start_strategy_swarm` steht bei aktivierter Paper-Steuerung bereit. Die lokale OpenAI-/Anthropic-Schnittstelle akzeptiert als Benutzernachricht `{"command":"start_swarm"}` oder `{"command":"stop_swarm"}`.
