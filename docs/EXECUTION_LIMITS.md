# Ausführungsgrenzen · Stand 19. November 2026

Diese Datei trennt belegte Papierfunktion von dem, was noch nicht produktionsreif ist.
Spreadwerk bleibt `PAPER_ONLY`; nichts hier ist eine Gewinngarantie oder eine echte Order.

## Multi-Quote-Papierkonto

`multi_quote_paper.py` führt ein transaktionales Papierkonto mit **getrennten Beständen
pro Quote-Währung** (EUR, USDT, USDC). Kauf, Teilverkauf und FX-Umtausch ändern Quote-Cash
und Position atomar in SQLite. `split_budget()` verteilt ein EUR-Budget auf bis zu 400
Märkte mit Positionsobergrenze und Mindestticket.

Belegt:

- 20 Positionen aus 1.000 EUR, je ca. 50 EUR, verteilt auf USDT und USDC
  (`python tools/multi_quote_demo.py --budget 1000 --limit 20 --reset`).
- 350 Positionen aus 1.000 EUR über alle liquiden Märkte (5 EUR, 288 USDT, 57 USDC);
  nach 0,1 % Gebühren 998,99 EUR Equity. Eine Position lag unter dem 1-EUR-Mindestticket.
  Das beweist die Buchhaltung, nicht die Profitabilität der Märkte.
- Gebühren, FX-Kreuzrate und getrennte Quote-Cashbestände in Tests.
- Keine Exchange-Order, kein Shorting, kein Hebel.

Noch nicht belegt / offen:

- Das Konto ist noch nicht an den laufenden Live-Stream und den Autopiloten angeschlossen;
  der Demo-Befehl nutzt einen Momentaufnahme-Preis, keinen Ausführungspfad mit Latenz.
- Keine Teilfüllungen, Orderbuch-Tiefe, Slippage-Kurve oder Börsen-Mindestmengen je Markt.
- FX-Kurse kommen aus dem breiten Universum; kein echter FX-Spread, keine Gebühr der
  Börse für die Umrechnung, keine Steuern.
- Kein Nachweis, dass 351 Märkte gleichzeitig liquide und profitabel handelbar sind.
  USDT/USDC sind Papierbestände, keine echte Handelsfreigabe.

## Bot-Netzwerk

`bot_network.py` mappt Research, Risiko, Trainer und Kritiker auf vier Router-Aufgaben.
Der lokale JSONL-Bus speichert jede Runde; der Rat hat keine Methode für Orders und
liefert nur ein Verdikt mit Mehrheitsentscheid. Der Test mit einem gefälschten Router
deckt Ausfall eines Providers und ungültige Verdikte ab.

Der Rat läuft jetzt beratend im `ai_review`-Schritt der Ein-Klick-Pipeline. Er hat
kein Orderrecht; sein Ergebnis wird nur gespeichert. Provider-Ausfälle werden pro Rolle
abgefangen und stoppen den Zyklus nicht.

## Kill-Linien, Korrelation, Triple-Barrier

- `strategy_risk.py`: Kill bei 2× getestetem Drawdown (mindestens +3 Prozentpunkte),
  nach 30 verlustreichen Live-Trades oder bei |Korrelation| > 0,6.
- `strategy_validation.py`: Triple-Barrier (Ziel, Stop, Zeit) und Nachbartest.
- Beides ist getestet, aber noch nicht an eine persistente Strategie-Registry und den
  Autopiloten angeschlossen.

## FinBERT

Der opt-in Integrationstest `tests/test_finbert_integration.py` hat mit einem kleinen
echten Reaktionskorpus (35 zeitgestempelte Texte) auf der CPU trainiert. Danach lief ein
Live-Batch mit `--model` auf dem lokalen Modell; `result["model"]` zeigte auf das lokale
Verzeichnis. Der Archiv-Lock blieb unverändert. Der Test läuft nur mit
`SPREADWERK_FINBERT_INTEGRATION=1`, weil er das gecachte Transformer-Modell lädt.

## Profitabilität

Backtests und Papier-PnL sind **kein Nachweis für Echtgeldprofit**. Dafür braucht es
einen längeren Forward-Paper-Test mit Kosten, Ausfällen, Regimewechseln und einer
unabhängigen Holdout-Periode. Die 351 Märkte sind ein Forschungsuniversum; die breite
Ausführung ist ein Papierkonto, keine Börsenanbindung.
