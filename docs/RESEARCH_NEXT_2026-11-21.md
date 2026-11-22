# Nächste Research-Schritte · 21. November 2026

**Modus:** `PAPER_ONLY`. Kein Ergebnis in diesem Dokument ist eine Orderfreigabe
oder ein Profitabilitätsnachweis. Der letzte vollständige Zyklus fand **0
qualifizierte Strategien, 0 bestandene Walk-Forward-Prüfungen und 0 bestandene
Schwarm-Holdouts**. Die 5-Gate-Schleuse bleibt zu.

## Was zuerst zählt

Die Reihenfolge ist nach **erwartetem Netto-Vorteil pro Prüfaufwand** sortiert,
nicht nach der größten Zahl im Backtest. Ein hoher Bruttoertrag, der an vier
Gebührenbeinen oder einem instabilen Holdout scheitert, ist kein Kandidat.

| Rang | Schritt | Warum jetzt | Datenlage | Status |
|---:|---|---|---|---|
| 1 | **Funding-/Basis-Carry mit Maker-Ausführung** | Der Bruttocarry ist positiv, aber die konservativen vier Gebührenbeine fressen ihn. Als Nächstes muss der Ausführungspfad (Limit-Fills, Queue, Adverse Selection) gemessen werden, nicht die Signalgrenze weiter optimiert. | Binance USDⓈ-M-Funding und Spot/Perp-Tageskerzen öffentlich; Maker-Fills fehlen | **gemessen:** Public 0/5 Beine ≤ 5 bp; Reduced-Annahme 5/5, aber **0 Promotion-Kandidaten** |
| 2 | **Cross-Sectional Funding-Carry** | Statt nur BTC/ETH: long die niedrigste, short die höchste Funding-Rate, delta-neutral. Diversifiziert den Carry und reduziert die Abhängigkeit von einem Markt. | dieselbe öffentliche Funding-Quelle | **gebaut und gemessen:** 53 Trades, Mittel −0,3615 %, Holdout −0,6901 %, **0 Kandidaten** |
| 3 | **Quartalsbasis / Kalender-Spreads** | Eine echte Terminkurve kann Carry ohne Perpetual-Funding liefern; Basis und Roll sind getrennt messbar. | Binance-Futures-Kurven öffentlich; Liquidität und Rollkosten prüfen | noch nicht gebaut |
| 4 | **Options-VRP/Skew mit punktgenauer Kette** | Strukturelle Volatilitätsprämie, aber ohne lizenzierte, zeitgestempelte Optionskette nicht ehrlich testbar. | fehlt | `insufficient_data` |
| 5 | **Survivorship-freies Aktienuniversum** | Jede Aktienrotation ist ohne Delistings nach oben verzerrt. Das ist ein Datenproblem, kein Strategieproblem. | Delisting-Register fehlt | blockiert |
| 6 | **Intraday-Liquidität / Orderflow** | Nur mit echten Orderbuch- und Fill-Daten prüfbar; die vorhandenen Tagesdaten reichen dafür nicht. | fehlt | zurückgestellt |
| 7 | **ML-Meta-Labeling** | Sinnvoll nur als Filter auf einer bereits positiven Primärstrategie. Ohne positive Basis ist es keine neue Edge. | vorhandene Labels, aber keine positive Basis | warten |

## 1 · Was gerade gebaut und gemessen wurde

`funding_carry.py` und `tools/funding_carry_report.py` messen einen
delta-neutralen Carry: **Spot long, Perpetual short**. Positives Funding wird
vom Short-Leg vereinnahmt; die Spot-Position hedged die Richtung. Das Modell
enthält:

- Funding-Zahlungen mit den tatsächlichen `markPrice`-Werten,
- die Basisänderung zwischen Spot und Perpetual,
- **vier Gebührenbeine** (Spot kaufen/verkaufen, Perp eröffnen/schließen),
- Signal nur aus Funding-Beobachtungen bis zum UTC-Close,
- Ausführung erst am **nächsten Tages-Open**,
- getrenntes Auswahl- und Holdout-Fenster, keine Orderfreigabe.

**Lauf mit 10 bp je Leg und Seite, 14 Tage Haltedauer, 5 Tage Lookback,
0,5 bp/8h Einstiegsschwelle:**

| Markt | Trades | Mittel netto | Brutto | Kostenbudget je Leg | Holdout netto | Kandidat |
|---|---:|---:|---:|---:|---:|---|
| BTCUSDT | 60 | −0,0843 % | +0,3157 % | 7,89 bp | −0,2341 % | nein |
| ETHUSDT | 60 | −0,0695 % | +0,3305 % | 8,26 bp | −0,2578 % | nein |
| SOLUSDT | 54 | −0,0926 % | +0,3074 % | 7,69 bp | −0,3851 % | nein |
| XRPUSDT | 54 | −0,0122 % | +0,3878 % | 9,70 bp | −0,2690 % | nein |
| BNBUSDT | 33 | −0,2769 % | +0,1231 % | 3,08 bp | −0,2803 % | nein |

Der Bruttocarry ist also vorhanden, aber die **Kostenhürde liegt bei rund
8 bp je Leg und Seite**. Bei 5 bp je Leg ist der Gesamtpfad für vier Märkte noch
positiv, der Holdout aber bereits negativ. Bei 10 bp ist der Holdout in allen
fünf Märkten negativ. Eine Haltedauer von 45–60 Tagen zeigt bei BTC/ETH kleine
positive Holdouts, aber nur wenige Trades und keine stabile Breite; das ist
Parameterempfindlichkeit, kein Promotion-Signal. **Kein Kandidat, keine
Echtgeld-Freigabe.**

## 2 · Nächster konkreter Schritt: Maker-Ausführung messen

Die größte Hebelwirkung liegt nicht in einer weiteren Funding-Schwelle, sondern
in der Frage, ob die Beine tatsächlich zu einem besseren Preis als dem
konservativen Taker-Satz gefüllt werden können. Dafür braucht es:

1. zeitgestempelte Orderbuch-Snapshots für Spot und Perp,
2. eine konservative Fill-Regel (nur wenn der Preis durch den Markt handelt),
3. Queue-/Adverse-Selection-Abschlag statt einer perfekten Fill-Annahme,
4. getrennte Rechnung für Maker-, Taker- und gemischte Ausführung,
5. denselben unberührten Holdout und dieselbe Kostenstress-Regel.

Ohne diese Daten bleibt die ehrliche Aussage: **Bruttocarry positiv, Netto
nach konservativen Kosten nicht belastbar.**

### 2.1 Maker-Lauf: Public verfehlt 5 bp, Reduced ist nur eine Annahme

`maker_execution.py` und `tools/maker_fill_report.py` verwenden die lokalen
Top-of-Book-Snapshots (38 je Markt und Seite, 5 Minuten, 2-s-Intervall, 380
Zeilen) und dieselbe Funding-Historie. Die Queue-Regel ist absichtlich
pessimistisch: Order am Touch, die gesamte angezeigte Größe gilt als Queue,
ein Fill entsteht nur nach Level-Clear oder vollständigem Queue-Verbrauch, und
der Preis wird um eine Adverse-Selection-Marge verschlechtert.

| Szenario | Kosten Spot/Perp | Beine ≤ 5 bp | Carry-Kandidaten | Holdout |
|---|---:|---:|---:|---|
| Public | 11 / 3 bp | 0 / 5 | 0 | alle negativ |
| Reduced (Annahme) | 3 / 3 bp | 5 / 5 | 3 | BTC +0,0459 %, ETH +0,0222 %, XRP +0,0110 % |

Die Reduced-Zeile ist **kein gemessener Fill**: 2 bp Maker auf Spot ist eine
Gebührenannahme, und die Snapshot-Stichprobe deckt nicht die historischen
Einstiegszeitpunkte der 14-Tage-Trades ab. Sie zeigt nur, dass das 5-bp-Ziel
unter dieser Annahme erreichbar wäre. **Promotion-Kandidaten bleiben 0.**

### 2.2 Cross-Sectional Funding-Carry: negativ

`funding_cross_section.py` geht long die niedrigste und short die höchste
Funding-Rate, jeweils delta-neutral als Spot-long/Perp-short bzw.
Spot-short/Perp-long. Bezahlt werden acht Gebührenbeine à 10 bp und 100 bp p. a.
Spot-Borrow. Lauf über dieselben fünf Märkte, 14 Tage Haltedauer:

| Fenster | Trades | Mittel netto | Treffer | Max. Drawdown |
|---|---:|---:|---:|---:|
| Gesamt | 53 | −0,3615 % | 16,98 % | 23,74 % |
| Holdout | 20 | −0,6901 % | 0 % | 12,94 % |

Die Cross-Section diversifiziert das Funding, aber die Kosten und die
Basisänderung dominieren. **0 Kandidaten, keine Promotion.**

## 3 · Ideen, die bewusst nicht sofort gebaut werden

- **Mehr Funding-Märkte** ohne Cross-Sectional-Regel: erhöht nur die
  Multiple-Testing-Last.
- **Höhere Haltedauer** allein: verbessert die Gebührenamortisation, erhöht aber
  Basis-, Margin- und Regime-Risiko; der Holdout bleibt dünn.
- **Hebel oder Kelly** auf einen negativen Netto-Pfad: verstärkt den Fehler.
- **Options-/Transkript-Signale** ohne punktgenaue Daten: wären erfunden.
- **Echtgeld** ohne bestandene fünf Gates und schriftlichen Vorwärtstest: bleibt
  gesperrt.

## Reproduzieren

```powershell
.\.venv\Scripts\python.exe -X utf8 tools\funding_carry_report.py --data-dir data --costs 10 --hold-days 14
.\.venv\Scripts\python.exe -X utf8 tools\funding_cross_section_report.py --data-dir data --costs 10 --hold-days 14
.\.venv\Scripts\python.exe -X utf8 tools\orderbook_capture.py --data-dir data --symbols BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,BNBUSDT --markets spot,perp --seconds 300 --interval 2
.\.venv\Scripts\python.exe -X utf8 tools\maker_fill_report.py --data-dir data
.\.venv\Scripts\python.exe -m unittest tests.test_funding_carry tests.test_funding_cross_section tests.test_maker_execution -v
.\.venv\Scripts\python.exe -X utf8 tools\full_review.py --data-dir data
```

Die Berichte liegen unter `data/backtests/funding-carry.json`,
`funding-cross-section.json` und `maker-fill.json`; die Snapshots unter
`data/global/orderbook/`. Alles ist lokal und nicht versioniert. Der Capture
braucht Netzwerkzugriff und ersetzt die Stichprobe, nicht die fehlende
historische Orderbuch-Historie.
