# YouTube-Recherche für Spreadwerk

Stand 19. November 2026. Die [Videoliste](video_research_manifest.csv) enthält für 100 Videos den Rang, die YouTube-ID, das Veröffentlichungsdatum, die Suchbegriffe als Kürzel und den Abrufstatus. Die ausgewerteten Untertitel sind darin mit Sprache, Zeitmarken und SHA-256 des temporären Exports belegt.

<!-- caption-checkpoint -->

**100 Videos erfasst, 85 Transkripte abgerufen.** Für 6 Videos wurde das vollständige Transkript gelesen, für 25 wurden relevante Passagen gelesen. Bei 54 wurde der vollständige Text per Stichwortsuche gesichtet. Für 15 Videos liegt in diesem Stand kein lesbarer Text vor. Bei 10 davon war der CLI-Abruf noch nicht abgeschlossen.

## Ausgewertete Transkripte

Für das Grid-Experiment von CoinCheck TV liegt eine [vollständige Transkript-Auswertung mit Zeitmarken](VIDEO_BPn8QK7epbs.md) vor.

| Datum, Kanal und Video | Aussage im Transkript | Was sich für Spreadwerk daraus ableiten lässt |
|---|---|---|
| 3. November · 3sat NANO · [Trading-Bots im Praxistest](https://www.youtube.com/watch?v=RzHUh7El2sM) | Der Bericht setzt ein zweitägiges Experiment mit 1.000 € an (0:29–0:56). Der gezeigte regelbasierte Bot löst mangels Signal keine Order aus (9:51–10:44). Der manuell ausgelöste Hebeltrade verursacht laut Bericht knapp 100 € Verlust und bestimmt den Vergleich (10:48–12:28). | Bei ausbleibendem Nettovorteil ist Aussetzen ein gültiges Ergebnis. Eingriffe separat protokollieren. Dauer, Positionsgrößen und Gebühren der Vergleichsarme angleichen. |
| 26. Oktober · Creator Magic · [AI Trading Is a Lie: I Lost Real Money Twice](https://www.youtube.com/watch?v=bp_u9Gzp1OU) | Der Autor meldet nach 30 Tagen ungefähr 786 $ aus 999 $ Startkapital, vor weiteren Kosten. Er nennt 40 $ KI-Kosten und beziffert die Bitcoin-Haltebenchmark im selben Zeitraum auf rund −3,5 % (1:18–2:49). Die Regeln wurden laut Autor 29-mal umgeschrieben (3:02–3:53). In einem früheren Versuch berichtet er rund 100 $ Handelsgewinn nach 22 Tagen bei etwa 530 $ monatlichen Infrastrukturkosten (4:15–5:23). Seine Münzwurf-Bots illustrieren die Auswahlverzerrung, handelten aber nur Bitcoin, während die KI mehrere Coins handelte (5:47–6:55). | Version, Parameter und Kosten vor der Paper-Phase festhalten. P&L vor und nach Handels-, Modell- und Betriebskosten zeigen. Halten, Aussetzen und eine feste Regel zeitgleich messen. Zufallsbenchmarks mit demselben Universum und denselben Kosten vergleichen. |
| 14. November · PEPATRADER · [Backtest auf tatsächlichem Orderflow](https://www.youtube.com/watch?v=Us15dba0_lI) | Der Autor gibt dem Bot alle 500 ms eine Momentaufnahme des aufgezeichneten Orderbuchs und der vorherigen Trades. Er unterscheidet, ob sichtbare Liquidität beim Erreichen gehalten, gehandelt oder storniert wurde (1:47–3:01, 3:34–4:23). Die Futures-Demo zeigt einen geänderten Bot. | Entscheidungen und Fill-Schätzung aus bis dahin bekannten Daten ableiten. Sichtbare Orderbuchmenge nach der angenommenen Latenz erneut prüfen. Verpasste, teilweise oder stornierte Gelegenheiten protokollieren. |
| 12. November · Trade Bot Factory · [Paper-Trading nach Gebühren](https://www.youtube.com/watch?v=nAkY6hFlK6U) | Laut Betreiber führte eine Strategie nach sieben Wochen ohne Trades. Eine andere verlor trotz mehrheitlich gewonnener Trades 22 %, über die Hälfte davon durch Gebühren. Der Betreiber trennt Varianten in eigene Spielgeldkonten und ändert pro Version eine Sache (2:02–3:18). | Weniger Orders als eigene Hypothese prüfen. Nettoergebnis gegen Aussetzen vergleichen und Parameteränderungen im selben Zeitfenster mit separaten Bilanzen beobachten. |
| 10. Oktober · Learn Every Day · [Binance-Rebalancing-Bot](https://www.youtube.com/watch?v=8jmgLqiE_G4) | Das Tutorial zeigt für ein Portfolio zwei Auslöser, nach Zeitplan oder bei Abweichung vom Zielanteil (2:21–3:12). Der Kanal bewirbt Börsenlinks. | Für das börsenübergreifende Inventar beide Auslöser als Paper-Vergleich testen. Eine Toleranzgrenze, Mindestmenge und erwartete Kosten machen die Vergleichsregel konkret. |
| 29. September · SharpeEdge · [Walk-Forward-Stresstest mit Machine Learning](https://www.youtube.com/watch?v=1_0d1peItok) | Im gezeigten Test über elf zeitlich getrennte Abschnitte stieg die Trefferquote durch den gelernten Filter laut Autor von 49 % auf 53 %. Er gibt einen p-Wert von 0,06 an und betrachtet die Verbesserung als unsicher (16:57–18:44). | Einen KI-Filter mit der identischen Regel ohne Filter vergleichen. Nettoergebnis und Risiko über Zeitfenster ausweisen. Die Trefferquote allein erfasst Gewinn- und Verlustgrößen sowie Kosten nicht. |
| 2. Oktober · Vasyl Lavrinenko · [Drawdown mit offenen Positionen](https://www.youtube.com/watch?v=oWmII4Xjxvk) | Das gezeigte Beispiel ergibt rund 1.600 $ maximalen Rückgang bei geschlossenen Positionen und rund 2.800 $ bei laufender Bewertung offener Positionen (0:01–1:17). | Den maximalen Rückgang auf dem gesamten bewerteten Paper-Konto berechnen. Bei Arbitrage-Rückläufern bleiben offene Coin-Bestände und einseitige Ausführungen darin sichtbar. |
| 18. Oktober · CoinCheck TV · [Grid-Bot-Simulation mit Claude](https://www.youtube.com/watch?v=BPn8QK7epbs) | Der Betreiber berichtet eine Optimierung vieler Varianten sowie einen Vergleich mit einem OKX-Futures-Grid. Er warnt davor, die Grid-Stufen so eng zu wählen, dass Handelsgebühren den Gewinn je Runde aufzehren (3:17–5:02, 17:08–17:34). | Für einen Spot-Grid-Test die Nettohürde je vollständiger Runde vorab festlegen. Die große Zahl getesteter Varianten verlangt einen unberührten Testzeitraum. Die Futures-Vorführung hat zusätzliches Hebel- und Liquidationsrisiko. |
| 3. November · hander quant · [Python-Backtests und Datenlecks](https://www.youtube.com/watch?v=mzXxkAdfswE) | Das Beispiel zeigt, dass ein Signal aus dem Tagesschluss erst für die nächste modellierte Ausführung verfügbar ist. Es diskutiert Gebühren, Bid-Ask-Spread und Slippage vor dem Vergleich mit einer Haltestrategie (1:37–2:04, 4:40–5:06). | Bei Spreadwerk eine Entscheidung mit dem tatsächlich verfügbaren Empfangszeitpunkt verknüpfen. Verkauf und Kauf nach Verzögerung mit Preisen und Mengen aus demselben kausalen Replay erneut prüfen. |
| 12. Oktober · Order of Randomness · [Market Making und Bestandsrisiko](https://www.youtube.com/watch?v=u4OMrMq2FCU) | Im Lehrmodell hängen Quotierung und Distanz zum Markt vom aktuellen Inventar ab. Die Ausführungswahrscheinlichkeit sinkt mit größerer Quotierungsdistanz. Das Kapitel hält die Annahmen zu Ankunftsraten und partiellen Ausführungen sichtbar (7:47–8:20, 1:11:55–1:12:25, 2:36:06–2:36:38). | Einen Bestandskorridor je Börse und zeitabhängige Wiederherstellung der Zielverteilung als messbare Hypothese ablegen. Fixe Maker-Fill-Raten bleiben eine Modellannahme, die eigene Eventdaten kalibrieren müssen. |
| 17. November · HFT Architecture · [Market-Making-Simulation](https://www.youtube.com/watch?v=dAb7P3Wk4Cs) | Das Modell setzt ein probabilistisches Warteschlangenmodell, 3 ms Latenz, immer vollständige Ausführung und keinen Markteinfluss an. Für die gezeigte Simulation wurden zwölf Tage eines Paars ohne Gebühren verwendet (10:04–10:32). | Maker-Varianten als eigene Simulation behandeln. Latenz, Warteschlange, Teilausführung und Gebühren gleichzeitig verschärfen, bevor ein Preisvorteil als handelbar gilt. |
| 15. August · Bot Autopsy · [432 Backtests und Handelsgebühren](https://www.youtube.com/watch?v=KCTLcXUZyig) | Der Autor berichtet 427 positive Konfigurationen vor Kosten und 22 nach Einbeziehung der Handelsgebühren. Er behandelt auch das schlechte Verhalten einer regelmäßig nach dem besten Vorjahresergebnis ausgewählten Einstellung (0:03–0:22, 6:28–6:52). | Alle berücksichtigten Varianten und deren Nettokosten protokollieren. Einen Parameterwechsel anhand vergangener Ergebnisse als eigene Strategie mit eigener Validierung behandeln. |
| 19. November · CryptoCheck · [Grid-Bots gegen Halten](https://www.youtube.com/watch?v=26IZeshZvyk) | Der Kanal startet laut eigener Erläuterung vorgefundene Grid-Konfigurationen zu mehreren Zeitpunkten in einem 60-Tage-Fenster und vergleicht sie inklusive Gebühren mit Halten. Eine außerhalb des Grid-Bereichs verbleibende Position wird als relevante Bedingung genannt (0:58–1:54). | Ein Grid-Paper-Test braucht einen Schlusswert für offenen Coin- und Cash-Bestand und mehrere vorab bestimmte Startzeitpunkte. Für die Kostenbasis ist der eigene Spot-Fee- und Mindestmengensatz maßgeblich. |
| 7. Oktober · ErrorFixer · [FreqAI-Paper-Vorbereitung](https://www.youtube.com/watch?v=TiT7HrBNfog) | Der Autor meldet für ein Paar und einen Monat neun Trades und −0,55 % nach den angesetzten Gebühren gegenüber einem Marktanstieg von etwa 6 %. Er beschreibt den Umfang als Test eines Zeitfensters (2:51–3:06, 3:40–4:14). | Automatisches Nachtrainieren zunächst in kleinen Paper-Vergleichen prüfen. Anzahl Trades und Dauer müssen sichtbar bleiben. |

Die Angaben stammen aus zeitcodierten Untertiteln. Die Handelszahlen sind Angaben der jeweiligen Videos. Für diese Versuche wurden keine vollständigen Ausführungsprotokolle unabhängig geprüft. Ob Spreadwerk netto einen Vorteil hat, entscheidet ein separater Replay mit Börsendaten und ein laufender, unveränderter Paper-Vergleich.

## Tests für Spreadwerk

1. **Ausführung messen.** Jede Preisabweichung mit Zeitstempeln und handelbarer Menge auf beiden Seiten erfassen. Nach der simulierten Verzögerung beide Seiten erneut prüfen. Geplatzte oder nur teilweise ausgeführte Orders und die Kosten zur Glattstellung separat zählen. Auf identischem Zeitraum gegen Aussetzen vergleichen.
2. **Bestände und Rebalancing in derselben Bilanz führen.** EUR und Coin je Börse reservieren. Im Paper-Test eine Variante mit festen Bestandsgrenzen sowie eine Variante mit gebührenbewusster Rückführung vergleichen. Gegenläufige Trades, Übertragungsdauer und Gebühren als getrennte Ursachen verbuchen. Bei kleinem Budget können Mindestmengen und Gebühren den ermittelten Vorteil aufzehren.
3. **Testphase vorab festlegen.** Vor Beginn Strategieversion, zeitliche Grenze, Märkte, Verzögerung, Gebühren, Mindestmengen und Positionslimit festschreiben. Historische Parameterwahl, anschließend ungesehener Replay und anschließende Papierphase zeitlich auseinanderhalten. Bei einer Regeländerung beginnt ein neuer unabhängig ausgewerteter Zeitraum.
4. **Risiko in Euro beobachten.** Offene Bestände zum ausführbaren Preis bewerten. Rückgang vom bisherigen Höchstwert, maximales offenes Risiko je Börse, offene einseitige Ausführungen und Zahl der Gelegenheiten nach Kosten gemeinsam ausweisen. KI-Aufrufe als Fixkosten ausweisen, wenn sie für die Strategie erforderlich sind.

Die Tests konkretisieren die Fragen aus den Transkripten für Spreadwerk. Die Werte für Latenz, Bestände und Kosten sind in den eigenen Paper- und Replay-Daten zu prüfen.

## Auswahl und Abruf

- 46 öffentliche YouTube-Suchen mit deutschen oder englischen Suchbegriffen und Zeitfilter von Juli bis November 2026 ergaben 514 Trefferzeilen und 408 eindeutige Video-IDs. Beispiele sind `crypto rebalancing bot`, `backtest order book`, `walk forward backtest`, `Freqtrade`, `trading bot position sizing drawdown` und `Trading Bot Selbstexperiment Geld verdienen KI`.
- Die Auswahl enthält 24 Beiträge zu Ausführung und Arbitrage, 12 zu Beständen und Grid-Bots, 23 zur Validierung, 10 zum Risiko, 15 zum Bot-Bau und 16 zu KI-Versuchen. Sie umfasst 80 Kanäle und Veröffentlichungen vom 5. Juli bis zum 19. November. Die Rangfolge gewichtet Bezug zu Spreadwerk, Aktualität und öffentlich erkennbare Hinweise auf überprüfbare Verfahren. Mehrfachtreffer helfen bei der Gewichtung. Auffällige Gewinnversprechen senken sie. Die Reihenfolge ist eine Arbeitspriorität aus dieser Suche.
- Alle 100 öffentlichen Videoseiten und Veröffentlichungsdaten wurden bestätigt. Die ausgewählte sichtbare deutsche oder englische Untertitelspur ergab in 91 Fällen HTTP 200 mit leerem Antwortkörper, in zwei Fällen einen Abruffehler. Zwei Seiten kündigten keine Untertitel an, fünf Seiten hatten Spuren in anderen Sprachen. Der direkte Abruf lieferte insgesamt null lesbare Texte. Eine leere Serverantwort belegt keinen fehlenden Untertitel, wie die zwei separat exportierten Videos zeigen.
- Im Chrome-Export wurden zehn der ausgewählten IDs geprüft. Zwei ergaben zeitcodierten Text. Bei einem Video blockierte eine Vorschaltwerbung den Export. Sechs Navigationen meldeten eine Zeitüberschreitung. Eine Seite meldete zunächst kein Transkript und war bei der erneuten Navigation nicht verfügbar. Dann meldete die Browser-Verbindung keine verfügbaren Browser mehr. [YouTube-Hilfe zu Transkripten](https://support.google.com/youtube/answer/15930243?hl=de)
- Der CLI-Abruf mit yt-dlp 2026.10.21 und dem Zertifikatsspeicher des Systems lieferte VTT-Dateien. Der Abruf aktivierte `--skip-download`, bevorzugte eine vorhandene Originalspur und begrenzte den Durchlauf auf zwei parallele Anfragen. Einzelne Downloads lieferten HTTP 429 oder benötigten einen späteren zweiten Versuch. Die Stichwortsuche erfasst den Text über die ganze Laufzeit. Ein Eintrag mit gelesenen Passagen gibt eine gezielte inhaltliche Sichtung an.
- Der alternative Filmot-Abruf war für die getesteten Seiten unzugänglich. Der Untertitelindex von Filmot hat laut eigener Dokumentation begrenzte Abdeckung. Die Rohtranskripte und der Zwischenstand der Abrufe liegen außerhalb des Repositorys. [Filmot-Dokumentation](https://filmot.com/faq)

<details>
<summary>Alle Suchabfragen</summary>

Für jede Abfrage galten `after:2026-07-01 before:2026-11-20` und die angegebene Sprache beziehungsweise Region.

| Kürzel | Sprache/Region | Suchbegriff | Trefferzeilen |
|---|---|---|---:|
| `de_test` | de/DE | `KI Trading Bot Selbstexperiment Krypto ChatGPT Claude Trading Bot Profit` | 20 |
| `en_test` | en/US | `I tested AI trading bot results Claude ChatGPT automated trading paper trading live test` | 20 |
| `en_ai` | en/US | `AI trading bot ChatGPT Claude crypto build algorithmic trading Python automation` | 20 |
| `en_backtest` | en/US | `Python algorithmic trading trading bot backtesting slippage fees vectorbt` | 5 |
| `en_validation` | en/US | `algorithmic trading backtest overfitting lookahead bias walk forward validation strategy` | 19 |
| `en_mid` | en/US | `algorithmic trading slippage trading fees order book crypto backtesting limit order order execution` | 14 |
| `en_arb` | en/US | `cross exchange crypto spot arbitrage trading bot order book fees Binance Coinbase Bitvavo` | 0 |
| `en_inventory` | en/US | `crypto spot automatic rebalancing portfolio inventory trading bot rebalancing` | 0 |
| `en_maker` | en/US | `Hummingbot market making trading bot Avellaneda Stoikov order book inventory` | 1 |
| `en_grid` | en/US | `crypto spot grid trading bot backtest grid bot Binance Pionex Bybit trading fees` | 12 |
| `en_risk` | en/US | `algo trading position sizing portfolio risk management backtest drawdown trading bot` | 20 |
| `en_ml` | en/US | `machine learning algorithmic trading model features backtesting trading bot validation lookahead` | 3 |
| `en_fq` | en/US | `Freqtrade FreqAI automated crypto trading bot backtest docker strategies` | 6 |
| `en_fw` | en/US | `NautilusTrader QuantConnect LEAN backtesting algorithmic trading bot paper trading` | 3 |
| `en_paper` | en/US | `paper trading simulation crypto trading bot Python Alpaca exchange shadow execution` | 1 |
| `de_bot` | de/DE | `Krypto Trading Bot Backtest Gebühren Risikomanagement Paper Trading Grid Arbitrage` | 0 |
| `de_eur` | de/DE | `Bitvavo Binance Krypto Arbitrage Trading Bot Deutschland Euro` | 0 |
| `en_pnl` | en/US | `Trading bot real results profits losses AI 30 day experiment` | 20 |
| `en_mis` | en/US | `trading bot benchmark random walk buy hold algorithmic trading AI test` | 10 |
| `en_llm` | en/US | `Claude Codex algo trading AI agent quantitative finance strategy paper backtesting` | 20 |
| `en_impact` | en/US | `market microstructure order book queue priority limit order backtest crypto simulation` | 1 |
| `en_break` | en/US | `algorithmic trading bot risk management kill switch trading live order handling` | 0 |
| `en_coin` | en/US | `Binance Bitvavo Kraken Coinbase API crypto spot automated trading bot` | 0 |
| `en_q` | en/US | `algorithmic trading Python trading strategy research backtesting walk-forward testing` | 20 |
| `en_aiincome` | en/US | `AI passive income trading bot reality experiment results cryptocurrency` | 20 |
| `en_tool` | en/US | `trading bot algorithmic trading AI build systematic rules alerts no code tradingview n8n` | 5 |
| `en_pro` | en/US | `quantitative trading systematic risk execution algorithmic trading strategy interview` | 11 |
| `en_inv2` | en/US | `rebalancing threshold crypto grid trading bot inventory skew adverse selection` | 0 |
| `broad_rebal` | en/US | `crypto rebalancing bot` | 16 |
| `broad_arb` | en/US | `crypto arbitrage trading bot` | 20 |
| `broad_humming` | en/US | `Hummingbot` | 15 |
| `broad_maker` | en/US | `market making crypto bot` | 20 |
| `broad_order` | en/US | `backtest order book` | 11 |
| `broad_paper` | en/US | `paper trading bot crypto` | 11 |
| `broad_binance` | en/US | `Binance spot grid trading bot` | 20 |
| `broad_bv` | de/DE | `Bitvavo Trading Bot` | 0 |
| `broad_de` | de/DE | `Trading Bot KI` | 20 |
| `broad_validate` | en/US | `walk forward backtest` | 11 |
| `broad_fees` | en/US | `trading bot fees slippage` | 0 |
| `broad_spread` | en/US | `arbitrage spot spread Binance Coinbase Kraken` | 17 |
| `broad_hft` | en/US | `market making backtest queue priority crypto` | 13 |
| `broad_loss` | en/US | `I lost money AI trading bot experiment` | 20 |
| `broad_nn` | en/US | `Algorithmic Trading with Python Google Colab Python Quants` | 19 |
| `broad_fq` | en/US | `Freqtrade` | 19 |
| `broad_risk` | en/US | `trading bot position sizing drawdown` | 11 |
| `broad_ki` | de/DE | `Trading Bot Selbstexperiment Geld verdienen KI` | 20 |

</details>
