# Research- und Dashboard-Stand · 22. November 2026

**Modus:** `PAPER_ONLY`. Kein Ergebnis in diesem Dokument ist eine Orderfreigabe
oder ein Profitabilitätsnachweis. Die 5-Gate-Schleuse bleibt zu; es gibt
weiterhin **0 Promotion-Kandidaten**.

## 1 · Was in diesem Lauf zusammengeführt wurde

### Ein Spielgeldkonto

- Das sichtbare Konto ist jetzt ausschließlich das **PaperLive-Konto** in
  `data/paper-multi-live.db` (Tick-/Multi-Quote-Ledger). Equity, PnL, Cash,
  Positionen, Abschlüsse und Kontoverlauf kommen aus diesem einen Ledger.
- Der ältere Arbitrage-Ledger (`data/paper.db`) ist **kein zweites Konto mehr**.
  Er bleibt als reiner Markt-Scanner für Chancen und Kostenfilter im Dienst,
  handelt aber nicht mehr (`running=False`) und wird nicht als Kontostand
  angezeigt. Seine Historie bleibt unangetastet.
- Die frühere „Prüfkonto“-Ansicht heißt jetzt **Ausführungsprüfung** und ist
  ausdrücklich eine Prüfstrecke, kein eigenes Handelskonto.
- Der Kopf zeigt nur noch **einen** Handelsknopf. Er startet und stoppt das
  PaperLive-Konto; der separate „Papier-Ticks“-Knopf ist entfallen.

### Zwei Ansichten statt einer überladenen Seite

- **Aufgeräumt** (Standard): Kontostand, Nettoergebnis, Drawdown, Trades, Cash,
  Positionen, Startkapital, Aktivität, Research-Status, Kurschart und Börsen.
  News-Band, Weltmärkte, Ausweitungsstatistiken und Systemdetails sind aus-
  geblendet oder liegen in `Kontodetails` / `Systemstatus`.
- **Profi**: dieselbe Seite mit News-Band, Weltmärkten, zusätzlichen
  Chartwerten, Systemdetails und allen eingeklappten Detailbereichen.
- Die Auswahl wird lokal gespeichert. Jedes Panel behält zusätzlich seinen
  eigenen „Einklappen/Ausklappen“-Schalter.

## 2 · Spot-Maker-Gebühren: realistisch erreichbar?

Der Carry handelt Binance Spot gegen Binance USDⓈ-M Perpetual. Für ein kleines
Retail-Konto ist der realistische Satz:

| Tarif | Spot-Maker | Perp-Maker | Voraussetzung |
|---|---:|---:|---|
| Binance Regular | 10,0 bp | 2,0 bp | Standard, keine VIP-Stufe |
| Regular + BNB-Rabatt | 7,5 bp | 1,8 bp | BNB-Gebührenrabatt aktiviert |
| VIP 1 | 9,0 bp | 1,8 bp | ≥ 1 Mio. USD Spot-Volumen **und** ≥ 5 BNB |
| Spot Maker Program | 0 bp | – | gesonderte Zulassung/Enrollment, kein Standardtarif |

Quellen: [Binance Spot-Gebühren](https://www.binance.com/en/fee/trading),
[Binance Liquidity Program](https://www.binance.com/en/vip-portal/liquidity-hub).
Das 0-bp-Programm wird **nicht** unterstellt: Es ist keine reguläre
Kontostufe und nicht allein durch kleine Paper-Umsätze erreichbar.

### Ergebnis auf derselben Snapshot-Stichprobe

Die Maker-Kosten enthalten den Maker-Satz **plus** den Adverse-Selection-
Abschlag des Modells (1 bp). Ein „Leg“ ist damit z. B. beim Realistic-Szenario
8,5 bp Spot und 2,8 bp Perp.

| Szenario | Spot/Perp je Leg | Beine ≤ 5 bp | Carry-Kandidaten | Holdout |
|---|---:|---:|---:|---|
| Public (Regular) | 11,0 / 3,0 bp | 0 / 5 | 0 | negativ |
| Realistic (BNB-Rabatt) | 8,5 / 2,8 bp | 0 / 5 | 0 | negativ |
| Reduced (Annahme) | 3,0 / 3,0 bp | 5 / 5 | 3 | BTC +0,0459 %, ETH +0,0222 %, XRP +0,0110 % |

**Die drei Reduced-Kandidaten bestehen mit realistischen Spot-Maker-Gebühren
nicht.** `reduced_survives_realistic = false`, `realistic_candidate_count = 0`.
Nur bei 3 bp Spot-Maker bestehen BTC und ETH knapp; XRP braucht die
2-bp-Annahme. Das ist eine Gebühren-Klippe, keine stabile Edge. **Promotion 0.**

## 3 · Spot- und Perp-Snapshots: derselbe Moment?

`tools/orderbook_capture.py` fragt Spot und Perp jetzt **gleichzeitig** pro
Symbol ab (`ThreadPoolExecutor`, beide Legs in einem Poll). Ein erfolgreicher
Poll schreibt nur, wenn **beide** Legs gültig sind, und versieht beide Zeilen mit:

- `pair_id` – gemeinsame Kennung des Polls,
- `pair_ts` – spätere lokale Empfangszeit,
- `leg_sent_ts` – lokale Absendezeit des jeweiligen Legs,
- `leg_ts` – Empfangszeit des jeweiligen Legs,
- `skew_ms` – gemessene Empfangsdifferenz.

`maker_execution.pair_snapshots()` paart zuerst über `pair_id`/`pair_ts` und
fällt nur bei alten Zeilen ohne Paar-Metadaten auf die nächste Empfangszeit
zurück. Paare jenseits des 500-ms-Budgets werden verworfen und separat als
`outliers` gezählt; sie werden nie nachträglich als „gleicher Moment“
umgedeutet. Ein Symbol gilt nur dann als „gleicher Moment“, wenn mindestens
80 % der Zeilen gepaart sind und das 95-%-Skew innerhalb von **500 ms** liegt.
Der Maker-Budget-Test verlangt diese Bedingung zusätzlich zu den 5 bp je Leg.

Die alte, sequenzielle Stichprobe lag bei **175 Paaren, p95 495 ms** – also
knapp an der Grenze. Die erste parallele Stichprobe über den öffentlichen
`data-api.binance.vision`-Spiegel war mit **Median 827 ms / p95 875 ms** noch
schlechter; dieser Spiegel antwortet auf dieser Maschine rund 850 ms langsamer
als `api.binance.com`. Nach dem Wechsel des Spot-Legs auf `api.binance.com`
(Perp bleibt `fapi.binance.com`) schrieb der Lauf **333 Paare** in 300 s mit
**Median 29 ms, p95 59 ms**; ein einzelnes XRP-Paar hatte einen 15-s-Ausreißer
und wird nicht als Paar verwendet. Der Maker-Report zählt danach **332 gültige
Paare, p95 62 ms, 1 Ausreißer, `same_moment=true`**.

Die langsame erste Stichprobe bleibt unter
`data/global/orderbook-slow-2026-11-22/`, die alte unpaired Stichprobe unter
`data/global/orderbook-unpaired-2026-11-21/` als Evidenz erhalten.

**Verbleibende Grenze:** Zwei öffentliche REST-Antworten sind keine atomare
Börsenaufzeichnung. Die Zeitstempel sind lokale Empfangszeiten, keine
Exchange-Sequenznummern und keine Queue-Position. Für einen belastbaren
historischen Maker-Test fehlt weiterhin eine lizenzierte Orderbuch-Historie mit
Level- und Trade-Updates. Der Paired-Capture verkleinert die Unsicherheit, er
beseitigt sie nicht.

## 4 · Paper-Forward-Test der drei Reduced-Kandidaten

`carry_forward.py` + `tools/carry_forward.py` registrieren **vor** dem ersten
Eintrag:

- Kandidaten: **BTCUSDT, ETHUSDT, XRPUSDT**,
- feste Gebührenannahme: **2 bp Spot-Maker + 2 bp Perp-Maker + 1 bp Adverse =
  3/3 bp je Leg und Seite** (ausdrücklich `measured_fill=false`),
- realistische Überlagerung: **8,5/2,8 bp** (Binance Regular + BNB-Rabatt),
- Haltedauer 14 Tage, Lookback 5 Tage, Einstiegsschwelle 0,5 bp/8 h,
- Horizont 90 Tage, mindestens 6 geschlossene Trades,
- Abbruch bei Drawdown > 1,5 %, 3 Verlusten in Folge, negativer Drift
  ≤ −0,10 pp, realistisch negativem Mittel, Datenlücke > 3 Tagen oder
  Funding-Coverage < 90 %,
- CUSUM auf der Abweichung vom Holdout-Baseline,
- `promotion_allowed=false`, `orders=0`.

Status am 22.11.2026: **`waiting_for_data`**, 0 geschlossene Trades, 0
Abbrüche. Der Test füllt sich erst mit Tagesdaten **nach** dem
Registrierungsdatum; frühere Trades werden nie nachgetragen.

Aktualisieren (nach dem UTC-Tagesabschluss):

```powershell
.\.venv\Scripts\python.exe -X utf8 tools\carry_forward.py --data-dir data --refresh
.\.venv\Scripts\python.exe -X utf8 tools\carry_forward.py --data-dir data
```

Der Gates-Lauf nutzt bewusst nur den Cache (`allow_fetch=False`), damit ein
kalter Cache nicht fünf zusätzliche Netzabrufe auslöst.

## 5 · Bereit für lange Trainings- und Backtest-Läufe

Der Autopilot ist bereits zyklisch: `continuous=true` startet nach einem
abgeschlossenen Lauf den nächsten, solange der Dienst läuft. Der Ein-Klick-
Knopf „Training starten“ setzt `scope=everything`, `all_models=true`,
`continuous=true`. Für einen langen Lauf:

1. `Spreadwerk-Paper.cmd` starten (Dienst auf `127.0.0.1:8766`, `PAPER_ONLY`).
2. „Training starten“ drücken. Der Kopf zeigt Phase, Prozent und den nächsten
   Job; „Training stoppen“ beendet nur den eigenen Lauf.
3. Rechner wach halten; der Dienst schreibt Jobs, Ledger und Berichte unter
   `data/autopilot/`, `data/models/` und `data/backtests/`.
4. Vor einem zweiten Lauf denselben Datenordner nicht parallel öffnen
   (`spreadwerk.lock`).

Der Backtest lernt nicht „von selbst“ im Sinne einer Garantie: Er prüft
Familien, Kosten, Holdouts und Walk-Forward-Fenster; ein positives Ergebnis
bleibt ein Kandidat, kein Ordersignal. Die aktuellen Gates liefern weiterhin
0 qualifizierte Strategien.

## 6 · Rangliste der nächsten Schritte

| Rang | Schritt | Status | Warum |
|---:|---|---|---|
| 1 | Ein Konto + ruhige/profunde Ansicht | **erledigt** | Weniger Fehlbedienung, klare Zahlen |
| 2 | Paralleler Spot/Perp-Capture + Skew-Gate | **erledigt** | Maker-Test bildet denselben Moment ab |
| 3 | Realistische Spot-Maker-Gebühren | **gemessen** | Reduced-Kandidaten fallen durch |
| 4 | Paper-Forward-Test mit Abbruchregeln | **registriert, wartet** | Erste echte Vorwärtsevidenz |
| 5 | Historische Orderbuch-Historie beschaffen | offen | Einzige Möglichkeit, Fills statt Annahmen zu messen |
| 6 | Weitere Funding-Märkte/Börsen | offen | Breite, aber nur mit Datenqualitäts-Gate |
| 7 | Quartalsbasis/Kalender-Spreads | offen | Carry ohne Perpetual-Funding |
| 8 | Breiter Walk-Forward über alle 351 Märkte | offen | Rechenzeit, kein Datenproblem |
| 9 | Options-VRP/Skew | blockiert | lizenzierte, zeitgestempelte Kette fehlt |
| 10 | Survivorship-freies Aktienuniversum | blockiert | Delisting-Register fehlt |
| 11 | Echtgeld-Adapter | **gesperrt** | `PAPER_ONLY`, 5 Gates, kein Kandidat |

## 7 · Reproduzieren

```powershell
.\.venv\Scripts\python.exe -X utf8 tools\maker_fill_report.py --data-dir data
.\.venv\Scripts\python.exe -X utf8 tools\carry_forward.py --data-dir data --register
.\.venv\Scripts\python.exe -X utf8 tools\carry_forward.py --data-dir data
.\.venv\Scripts\python.exe -X utf8 tools\orderbook_capture.py --data-dir data --symbols BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,BNBUSDT --markets spot,perp --seconds 300 --interval 2
.\.venv\Scripts\python.exe -X utf8 tools\full_review.py --data-dir data
.\.venv\Scripts\python.exe -m unittest tests.test_maker_execution tests.test_orderbook_pairing tests.test_carry_forward tests.test_single_paper_account -v
```

Berichte: `data/backtests/maker-fill.json`, `carry-forward.json`,
`research-summary.json`. Die Forward-Registrierung liegt unter
`data/forward-test/carry-registration.json`. Alles ist lokal und nicht
versioniert.
