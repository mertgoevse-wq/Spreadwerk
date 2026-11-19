# Spreadwerk – vollständige Projektanalyse

**Stand:** 19. November 2026, ca. 18:30 UTC
**Repository:** `C:\Users\Win11 Pro\Documents\ChatGPT\Tradingbot`
**Branch:** `main`, kein Git-Remote konfiguriert
**Betriebsmodus:** `PAPER_ONLY` (ausschließlich Spielgeld, keine echten Orders)
**Zweck dieses Dokuments:** Vollständige, kopierfertige Bestandsaufnahme für ChatGPT: Was ist Spreadwerk, was ist implementiert, was ist verifiziert, was fehlt, wo sind Risiken, und was wäre als Nächstes zu tun.

---

## 1. Kurzfassung

Spreadwerk ist ein lokal laufendes Research- und Paper-Trading-System für **Krypto-Arbitrage zwischen fünf europäischen Spotbörsen** (Kraken, Coinbase, Bitstamp, Bitvavo, Binance) in EUR. Es kombiniert:

- Live-Marktdaten über WebSockets und REST,
- eine gebühren- und slippagebewusste **Papier-Arbitrage** mit zwei Bestätigungen,
- ein unabhängiges **Vorwärts-Prüfkonto** für eine eingefrorene Binance↔Bitvavo-Strategie,
- eine **historische Tardis-Quote-Replay-Auswertung**,
- ein **ML-Labor** (LightGBM-Walk-Forward, PyTorch-LSTM, FinRL/PPO, Orderbuch-Modell, FinBERT-Sentiment),
- ein **fail-closed Live-Gate** mit fünf Prüfungen und manueller Freigabe,
- eine **Provider-/Rollen-Verwaltung** inklusive lokaler OpenClaw-Brücke und MCP-Server,
- ein Vanilla-JS-Dashboard mit nativer Windows-WebView-Hülle.

Der wichtigste Befund: **Das System ist technisch weit fortgeschritten, aber es hat bislang keinen einzigen Paper-Trade ausgeführt und keinen positiven Netto-Umlauf nachgewiesen.** Alle fünf Live-Gate-Prüfungen bis auf den Drawdown sind offen. Es gibt **keinerlei echte Börsen-Order-Schnittstelle**; „Live“ ist bewusst nur ein Konfigurations- und Sicherheitszustand. Spreadwerk ist damit derzeit ein Mess-, Lern- und Validierungssystem, kein handelnder Bot.

---

## 2. Produktidee und Grundregeln

Spreadwerk verfolgt eine einfache Hypothese: Zwischen zwei Börsen kann derselbe Coin gleichzeitig unterschiedlich viel in EUR kosten. Wenn der Preisunterschied die Gebühren, die Slippage und einen Sicherheitspuffer übersteigt, könnte ein Kauf auf der einen und ein Verkauf auf der anderen Börse einen Gewinn ergeben.

Die Umsetzung folgt bewusst strengen Regeln:

1. **Paper only.** Es werden keine echten Orders gesendet. Es existiert kein Exchange-Order-Client, keine API-Schlüssel für den Handel, keine Auszahlungslogik.
2. **Vorfmanziertes Kapital.** Jede simulierte Ausführung setzt Guthaben auf beiden Börsen voraus. Es gibt keine simultane Übertragung und keine Kreditannahme.
3. **Zwei Bestätigungen.** Ein Signal muss zweimal – im Abstand von 250 ms – bestätigt werden, bevor es als Ausführung gilt.
4. **Kostenwahrheit.** Gebühren, Slippage, Mindestmengen und ein Nettopuffer fließen in die Entscheidung ein.
5. **Fail-closed Live-Gate.** Echtgeld wäre nur nach fünf bestandenen Prüfungen plus manueller Freigabe möglich. Diese Freigabe ist nicht erteilt.
6. **Keine Schönfärbung.** Verworfene Gelegenheiten werden gezählt, historische Daten werden chronologisch getrennt, und ein negatives Ergebnis bleibt ein negatives Ergebnis.

---

## 3. Technische Architektur

### 3.1 Prozess- und Threadmodell

Spreadwerk ist eine einzige Python-Anwendung ohne Web-Framework. Der HTTP-Server läuft auf `127.0.0.1:8766`. Innerhalb des Prozesses arbeiten mehrere Hintergrund-Threads:

- **Markt-Feeds:** je ein Thread für Kraken, Coinbase, Bitstamp (WebSocket), Bitvavo (REST-Polling) und Binance (Depth-WebSocket plus REST-Referenzkurse).
- **Paper-Engine:** ein Thread, der Quotes einsammelt, Gelegenheiten berechnet, Bestätigungen prüft und Fills verbucht.
- **Modell-Dienste:** begrenzte Worker für Trainings-, Live-Schatten- und Sentiment-Aufgaben.
- **Research:** ein eigener Thread für die historische Tardis-Auswertung.
- **OpenClaw-Brücke:** ein lokaler HTTP-Server auf `127.0.0.1:18790`, der OpenAI-kompatible Anfragen an die OpenClaw-CLI weiterreicht.

Die Oberfläche ist eine Single-Page-App aus `static/index.html`, `static/app.js`, `static/workbench.js` und `static/style.css`. Es gibt keinen Build-Schritt, kein npm, kein React/Vue. Das ist bewusst schlank und wartungsarm, bedeutet aber auch: keine Komponentenarchitektur, kein Bundling, keine Typprüfung im Frontend.

### 3.2 Datenfluss

```
Börsen-WebSockets / REST
        │
        ▼
MarketFeed (Normalisierung, Frische, Regeln, Katalog)
        │
        ├──► /api/state ──► Dashboard (Quotes, Opportunities, Konten, Gate)
        │
        ├──► PaperArbitrage ──► paper.db (Fills, Bestände, Historie)
        │
        ├──► Qualification ──► qualification-v1.db (Vorwärts-Prüfkonto)
        │
        ├──► Allocator (20 € deploybar, Bestands-/Spread-Scoring)
        │
        ├──► LiveGate (5 Prüfungen, Konfiguration, Kill-Switch)
        │
        └──► ModelLive (1-s-Schattenmodell, nur im Speicher)
```

Historische Daten laufen getrennt davon:

```
Tardis-Archive ──► research.py (Quote-Replay, Kalibrierung, Holdout)
                      │
                      └──► research_report.json

Binance-Archive ──► strategy_lab.py (Walk-Forward, LightGBM)
                      ├──► crypto_daily.json
                      ├──► training_ledger.jsonl (bei neuen Läufen)
                      └──► orderbook_lab.py ──► crypto_orderbook_1m.json

model_experiments.py ──► experimental-lstm.json / experimental-ppo.json
```

### 3.3 Persistenz

- `data/paper.db` – Papierkonto, Fills, Bestände, Equity-Historie.
- `data/qualification-v1.db` – unabhängiges Prüfkonto.
- `data/models/*.json` – Trainingsberichte, Modellmetriken, Ledger.
- `data/research_report.json` – letzter historischer Bericht.
- `data/optimizer.json` – Research-Automatik (aktiviert, Scope `recent`, letzter Stichtag 1. November 2026).
- `data/provider-registry.json` – Providerprofile; API-Schlüssel per Windows-DPAPI verschlüsselt.
- `data/openclaw/` – mitgelieferte OpenClaw-Laufzeit und Proof-Artefakte (ca. 637 MB, kein Kernbestandteil).

---

## 4. Module im Einzelnen

### 4.1 Marktdaten (`market.py`, `bitvavo_market.py`)

`market.py` ist mit 1.017 Zeilen das größte Infrastrukturmodul. Es entdeckt native EUR-Spotmärkte, abonniert Börsen-Feeds, normalisiert Orderbücher und kennzeichnet Datenqualität.

- **Kraken:** WebSocket, Ticker-Kanal mit BBO-Events, dynamisches Abonnieren von bis zu 100 Symbolen pro Schritt.
- **Coinbase:** WebSocket-Orderbuch, Produktkatalog, Regeln.
- **Bitstamp:** WebSocket-Ticker, Katalog und Präzisionsregeln.
- **Binance:** Depth-WebSocket für priorisierte Symbole, REST-Referenzkatalog, separate Preisindikationen, falls kein Orderbuch vorliegt.
- **Bitvavo:** REST-Polling; Orderbücher für BTC, ETH, SOL, XRP, LINK im Sekundentakt, Preisindikationen für weitere Märkte im Zwei-Sekundentakt.

Wichtige Eigenschaften:

- **Frischeprüfung:** Kurse außerhalb eines engen Zeitfensters werden verworfen; Indikationen haben ein eigenes, längeres Fenster.
- **Regeln:** Mindestmengen, Mindestgegenwerte und Schrittweiten werden je Börse und Symbol geprüft.
- **Katalog:** Jede Börse meldet `listed`, `eligible`, `subscribed`, `observable`, `fresh` und `indications`.
- **Keine stillen Lücken:** Nicht beobachtbare Märkte werden als solche ausgewiesen, nicht als handelbar.
- **Reconnect:** Exponentielles Backoff bis 60 s, Statusmeldungen im Dashboard.

Aktueller Live-Stand: 386 frische Quotes; Kraken 292 von 492 handelbaren Märkten, Coinbase 29/31, Bitstamp 55/71, Bitvavo 5/5, Binance 5/5.

### 4.2 Papier-Arbitrage (`arbitrage.py`, 402 Zeilen)

`PaperArbitrage` simuliert den Kauf auf einer Börse und den Verkauf auf einer anderen. Jeder Fill nutzt **vorfinanzierte Bestände**; es gibt keine Transfers und keine Short-Positionen.

- Startkapital 25 €, aufgeteilt auf zwei Börsen; Seed-Coins auf der Startbörse.
- Gebühren je Börse konfigurierbar (Standard: Kraken 80 bp, Coinbase 60 bp), Slippage 5 bp, Mindestnettopuffer 10 bp.
- Zwei Bestätigungen im Abstand von 250 ms.
- Prüfung von Mindestmengen, Mindestgegenwerten und verfügbaren Beständen.
- Fills werden in SQLite gespeichert; Equity-Historie und Drawdown werden fortgeschrieben.
- Verworfene Gelegenheiten werden nach Grund gezählt (u. a. „zu teuer“).

Aktueller Stand: **0 Trades**, 46 wegen Kosten verworfene Gelegenheiten, Equity 24,85 €, PnL −0,15 €, Cash 12,52 €, max. Drawdown 0,78 %. Der BTC-Bestand auf Coinbase macht den Rest des Kontowerts aus.

### 4.3 Vorwärts-Prüfkonto (`qualification.py`, 154 Zeilen)

Ein bewusst separates, unabhängiges Papierkonto für **eine eingefrorene Strategie**: BTC/EUR, Kauf auf Binance, Startbestand auf Bitvavo, 25 €, 5 € Mindestgegenwert, Gebühren 10 bp bzw. 25 bp, Slippage 5 bp, Nettopuffer 10 bp, Zyklushürde 65 bp.

- 29.714 abgeglichene Frames seit dem Start.
- **0 vollständige Umläufe.**
- Bester beobachteter Nettoabstand: −35,59 bp (Binance→Bitvavo) bzw. −39,58 bp (Bitvavo→Binance).
- Vorteil gegenüber Baseline: 0,00 €; Equity 24,91 €; max. Drawdown 0,19 €.

Das Prüfkonto ist damit ein sauberer Negativbefund: Bei den aktuellen Gebühren und Spreads ist die Strategie nicht profitabel.

### 4.4 Kapitalallokation (`allocator.py`, 376 Zeilen)

Der Allocator verteilt Mikrokapital auf Märkte anhand von Spread, Tiefe und einem ML-Gate. Regeln:

- Budget 25 €, Reserve 20 % (5 €), deploybar 20 €.
- Maximal 40 % in einem Coin.
- Inventory-Skew-Idee aus dem Market-Making (Hummingbot-inspiriert): Bestände werden bei der Quotierung berücksichtigt.
- 374 handelbare Märkte eligible; 20 € auf zwei Märkte verteilt, 0 € unallocated.

Die Allokation ist ein **Planungsartefakt**, keine Ausführung. Sie zeigt, wie das Kapital theoretisch verteilt würde, ohne dass Orders entstehen.

### 4.5 Live-Gate (`live_gate.py`, 244 Zeilen)

Fünf Prüfungen, alle fail-closed:

| Prüfung | Status am 19.11.2026 |
|---|---|
| Mindestens 3 verifizierte Trainingsläufe | **0/3**, nicht bestanden |
| Walk-Forward-ML-Qualifikation | **kein Markt qualifiziert** |
| Vorwärts-Prüfkonto mit ≥ 5 positiven Umläufen | **0/5**, Netto 0,00 € |
| Maximaler Drawdown < 5 % | **bestanden**, 0,78 % |
| Manuelle Bestätigung & Kill-Switch | **gesperrt**, Bestätigung ausstehend |

Zusätzlich existieren Konfigurationsgrenzen für Budget, Coin-Anteil, Reserve, Tagesverlust und Kill-Switch. Die manuelle Freigabe erwartet die wörtliche Eingabe `ECHTGELD-FREIGABE`. Selbst dann gäbe es keine Order-Schnittstelle – das Gate ist eine Sicherheitsschicht, kein Handelsfreigabeautomat.

### 4.6 Historische Research (`research.py`, `research_catalog.py`, `research_staging.py`)

Die Research-Pipeline lädt öffentliche Tardis-Archive (Quotes) für fünf Börsen und fünf Symbole, kalibriert Puffer auf drei Stichtagen (1. August, 1. September, 1. Oktober) und prüft auf einem separaten Holdout (1. November).

- Chronologische Trennung von Kalibrierung und Prüfzeitraum.
- 250-ms-Verzögerung, Gebühren, Slippage, Mindestmengen.
- Staging-Audit: Downloads werden nach dem Lauf gelöscht und die Löschung wird geprüft.
- Fortschritt wird im Dashboard angezeigt (Phase, Prozent, aktuelle Datei, verarbeitete Zeilen).

Letzter abgeschlossener Bericht (14:19 UTC):

- 932.102 Beobachtungen, 737.815 Trainingszeilen, 194.287 Holdout-Zeilen.
- 56.369 Holdout-Signale, davon **28.266 nach Kosten und Wartezeit positiv**.
- Alle positiven Signale kauften auf Binance.
- 90 Archive erstellt, 90 gelöscht, 0 verblieben, Löschung verifiziert.
- Der positive Befund konzentriert sich auf den **1. November 2026**, als Binance nach einem Sicherheitsvorfall Auszahlungen ausgesetzt hatte. Im Kalibrierungszeitraum war Binance→Bitvavo bei 0 von 29.606 Entscheidungszeitpunkten positiv; der beste Wert lag bei −41,62 bp. Die separat untersuchte BTC-Rückrichtung war an diesem Tag ebenfalls negativ. Der beobachtete Vorteil ist damit **ereignisgetrieben und nicht als wiederholbar belegt**.
- Ein 25-€-BTC-Zyklus hätte unter günstigen Annahmen 0,028 € zusätzlich ergeben – wirtschaftlich irrelevant.

Aktuell läuft ein **neuer Research-Lauf**: 9 von 20 Markttagen abgeschlossen (45 %), aktuell 1. September, XRP/EUR, 14,97 Mio. verarbeitete Updates. Der Lauf startete bei aktiviertem Optimizer (Stichtag 1. November 2026). Während er läuft, hält er den Datenordner exklusiv; ein paralleler Trainingslauf ist dadurch blockiert.

### 4.7 ML-Labor

**`strategy_lab.py` (518 Zeilen)** – chronologisches Offline-Training:

- LightGBM mit Walk-Forward, drei Folds, DI-Guard gegen Data-Leakage.
- Merkmale aus Tageskerzen (Profil `crypto_daily`, Horizont 4) und weiteren Profilen.
- 25-€-Simulation, Ausführung zum nächsten Eröffnungskurs, Restbestände werden nach Verkaufskosten bewertet.
- Schreibt `crypto_daily.json`, `training_ledger.jsonl` (bei neuen Läufen) und einen Bericht je Profil.
- Optional werden LSTM/PPO und das Orderbuch-Modell mit ausgeführt.
- Ergebnis des letzten erfolgreichen Laufs (13:36 UTC, nur BTC und ETH): **kein Markt qualifiziert**. Die Strategie endet in allen sechs Folds unter dem Startkapital (22,16–23,36 €); im BTC-Bullenlauf 2023/24 steht −6,55 % Strategie gegen +68,80 % passives Halten. Die Trefferquote liegt zwischen 30,9 % und 45,9 %.
- Ein am 18:08 UTC gestarteter neuer Lauf scheiterte sofort am exklusiven Staging-Lock des laufenden Research-Jobs (`RuntimeError: Ein historischer Trainingslauf verwendet diesen Datenordner bereits.`). Der Status steht auf `error`, das Ledger ist leer.

**`model_data.py` (443 Zeilen)** – lädt Binance-/Tardis-Archive, entdeckt Märkte über mehrere Börsen, hält die chronologische Reihenfolge ein, sampelt Monate.

**`model_experiments.py` (248 Zeilen)** – LSTM (PyTorch) und FinRL/PPO (Stable-Baselines3-Fallback) auf demselben Holdout; schreibt `experimental-lstm.json` bzw. `experimental-ppo.json`. Forschungscharakter, keine Handelsfreigabe.

**`model_portfolio.py` (106 Zeilen)** – konservative Long-only-Papierbuchhaltung für die nächste Kerze.

**`model_features.py` (193 Zeilen)** – kausale Merkmale, die von Archivkerzen und Live-Orderbüchern gemeinsam genutzt werden.

**`model_live.py` (122 Zeilen)** – 1-Sekunden-Schattenmodell auf LightGBM. Roh-Snapshots bleiben im Speicher. Aktuell: `hold_only`, 1.368 Samples, 1.131 Labels, Validierung mit 122 Trainings- und 45 Testzeilen, **nur ein einziges Label (HOLD)** – das Modell ist statistisch degeneriert und derzeit ohne Nutzen.

**`orderbook_lab.py` (129 Zeilen)** – ein öffentlicher BTC/EUR-Handelstag von Binance, 267.252 Kursaktualisierungen, 1.410 Beispiele, drei Prüffenster. Kein vollständiger Umlauf, `qualified=false`.

**`sentiment_worker.py` (179 Zeilen)** – FinBERT auf der CPU in einem separaten Prozess; Ausgabe sind Scores, nie Rohtext.

**`model_services.py` (439 Zeilen)** – begrenzte Hintergrund-Worker, Statusverwaltung, Trainings-/Live-/Sentiment-Orchestrierung, FinBERT-Finetune.

### 4.8 KI-Beratung und Provider

**`provider_registry.py` (513 Zeilen)** – Profile für OpenAI-kompatible Anbieter, Anthropic und lokale Endpunkte; API-Schlüssel per Windows-DPAPI; Rollen `fast_decision`, `trainer`, `analyst`; Modellkataloge; Timeouts (lokal bis 120 s).

**`providers.py`** – HTTP-Clients für OpenAI Chat Completions und Anthropic Messages.

**`model_advisor.py`** – begrenzte Modellberatung und Trainings-Review; liefert Empfehlungen wie `TUNE_FEATURES`, keine Ausführung.

**`openclaw_bridge.py` (277 Zeilen)** – lokale OpenAI-kompatible Brücke auf Port 18790. Sie übersetzt Rollen in `openclaw infer model run --local`, entfernt Tool-Calls und gibt nur Text zurück. Timeout 110 s. Drei Profile sind registriert: „OpenClaw · Schnelle Entscheidung“, „… KI-Trainer“, „… Analyst“ mit den Modellen `openclaw/fast`, `openclaw/trainer`, `openclaw/analyst`.

**`openclaw_mcp.py` (222 Zeilen)** – MCP-Server über Streamable HTTP unter `POST /mcp` auf Port 8766. Tools: `spreadwerk__status`, `spreadwerk__research`, `spreadwerk__qualification`, `spreadwerk__start_model_study`. Read-only, außer ein Paper-Study-Start wird explizit erlaubt. Global in OpenClaw registriert; der Agent hat `spreadwerk__status` erfolgreich aufgerufen („Spreadwerk meldet 0 simulierte Trades“).

Bekannte Reibung: `openclaw mcp add` und `openclaw doctor` verweigern im laufenden Zustand mit „requires exclusive offline state ownership“. Der Gateway-Endpunkt für Chat Completions ist deaktiviert (404); die Brücke ist der funktionierende Workaround.

### 4.9 Desktop und Oberfläche

**`desktop.py` (206 Zeilen)** – startet den Server und öffnet ein natives Fenster über WebView2/pywebview.

- Wird bereits eine Instanz betrieben, öffnet sich der Browser statt eines zweiten Fensters.
- Ist das WebView2-Profil belegt, wird ein privates Profil verwendet.
- Schlägt WebView fehl, gibt es einen Browser-Fallback mit 45 Minuten Idle-Lebensdauer.
- Ladegrenze: 30 s.
- Verifiziert: Fenster mit Titel „Spreadwerk“ und `msedgewebview2`-Kindprozess, keine neuen Startfehler.

**Frontend** – `index.html` (686 Zeilen), `app.js` (749), `workbench.js` (1.221), `style.css` (912). Enthält:

- Live-Ticker, Quote-Tabelle, Opportunities, Börsenstatus.
- Werkbank mit Providerverwaltung, Modellkarten, Strategie-/Ledger-Ansicht, Trainer-Coach.
- Kapital-, Gate- und Prüfkonto-Panels.
- Trainings-/Research-Fortschritt, Zusatzmärkte, Qualifikationsanzeige.
- PWA-Manifest mit SVG-Icon – aber **kein Service Worker**, also keine Offline-Funktion.

---

## 5. Aktueller Live-Zustand (19.11.2026, ~18:30 UTC)

| Bereich | Wert |
|---|---|
| Modus | `PAPER_ONLY`, `running=true` |
| Börsen | 5: Kraken, Coinbase, Bitstamp, Bitvavo, Binance |
| Frische Quotes | 386 (Kraken 292/492, Coinbase 29/31, Bitstamp 55/71, Bitvavo 5/5, Binance 5/5) |
| Gelegenheiten | 30 berechnet |
| Papierkonto | 25,00 € Start, 24,85 € Equity, −0,15 € PnL, 0 Trades, 12,52 € Cash |
| Drawdown | 0,78 % (0,19 €) |
| Kostenblockiert | 46 Gelegenheiten |
| Prüfkonto | 29.714 Frames, 0 Umläufe, 0,00 € Vorteil, 24,91 € Equity |
| Allokation | 20 € von 20 € deploybar verteilt, 374 eligible, 2 Märkte |
| Live-Gate | gesperrt, 1 von 5 Prüfungen bestanden |
| Research | läuft, 9/20 (45 %), 1. September, XRP/EUR |
| Letzter Research-Bericht | 28.266 positive Holdout-Signale, aber nur im Binance-Vorfallsfenster |
| Live-Schattenmodell | `hold_only`, 1.368 Samples, 1.131 Labels, Validierung nur HOLD |
| KI | OpenClaw · Schnelle Entscheidung, `openclaw/fast`, automatisch, Aktion HOLD, 60,6 s Latenz |
| Strategie-Historie | `error`: Lauf am 18:08 am Staging-Lock gescheitert; letzter erfolgreicher Bericht 13:36 (2 Märkte, `qualified=false`) |
| Trainer-Review | `TUNE_FEATURES`, 0 Trades, 24,84 €, nicht live-ready |
| Optimizer | aktiviert, Scope `recent`, letzter Stichtag 1. November 2026 |

Ports: Spreadwerk 8766, OpenClaw-Brücke 18790, OpenClaw-Gateway 18789, Ollama 11434. Alle vier antworten mit HTTP 200.

---

## 6. Was ist implementiert, was ist verifiziert, was fehlt?

### 6.1 Verifiziert (durch Lauf, Test oder Live-Aufruf belegt)

- Start des Servers und Laden des Dashboards.
- Natives Desktop-Fenster inklusive WebView2-Fallback.
- Live-Quotes von allen fünf Börsen.
- Papierkonto, Equity-Historie und Drawdown-Berechnung.
- Unabhängiges Prüfkonto läuft und zählt Frames.
- Research-Replay inklusive Staging-Löschung und Löschprüfung.
- 127 Tests erfolgreich, 1 übersprungen; `node --check` und `py_compile` erfolgreich.
- MCP-Tool-Aufruf aus OpenClaw.
- OpenClaw-Rollenbrücke: Live-Entscheidung `HOLD` und Trainer-Review `TUNE_FEATURES` kamen über die Brücke.
- Live-Gate korrekt gesperrt, Drawdown-Prüfung bestanden.
- Allokator liefert plausible Verteilung.

### 6.2 Implementiert, aber nicht (mehr) aktuell belegt

- LightGBM-Walk-Forward: Code vorhanden, letzter Bericht jedoch aus der Zeit vor den heutigen Features und nur mit zwei Märkten.
- LSTM/PPO-Experimente: Code und Berichte vorhanden, aber kein qualifiziertes Ergebnis.
- Orderbuch-Modell: ein Tag, keine abgeschlossenen Umläufe, `qualified=false`.
- FinBERT-Sentiment: Worker und Cache vorhanden (5,3 GB HuggingFace-Cache), aber kein aktueller Score im Live-Betrieb nachweisbar.
- `training_ledger.jsonl`: wird vom Code geschrieben, existiert aber noch nicht, weil seit Einführung kein erfolgreicher Trainingslauf abgeschlossen wurde.
- `crypto_daily.json`: vorhanden (13:36 UTC), aber aus der Zwei-Markt-Ära: keine `scope`-, `venues_covered`-, `models_trained`- oder `cleanup`-Felder, `qualified=false`.
- `trainer_review.json`: `TUNE_FEATURES`, 0 Trades, 24,84 €, empfiehlt Feature-Tuning – und (regelwidrig) einen echten Trade-Test.

### 6.3 Teilweise implementiert

- **Research-Automatik:** Der Optimizer startet Läufe, aber es gibt keinen feinen Scheduler, keine Inkrementalität und keine automatische Berichtsversionierung.
- **ML-Gate:** Der Allokator nutzt ein ML-Gate, aber das Live-Schattenmodell liefert nur HOLD und ist damit ohne Diskriminationskraft.
- **Provider-Rollen:** Drei Rollen sind verdrahtet, aber die Latenz von 44–63 s pro Aufruf macht sie für Arbitrage-Entscheidungen unbrauchbar; sie sind Beratung, nicht Ausführung.
- **PWA:** Manifest vorhanden, Service Worker fehlt.
- **Windows-Integration:** WebView2 und DPAPI sind Windows-spezifisch; der Server selbst wäre portabel.

### 6.4 Nicht implementiert (bewusst oder als Lücke)

1. **Echte Orderausführung.** Kein Exchange-Client, keine API-Keys für Trading, keine Order-/Cancel-/Status-Logik.
2. **Transfers und Rebalancing.** Arbitrage setzt vorfinanzierte Bestände voraus; Coin- und EUR-Transfers zwischen Börsen werden nicht modelliert.
3. **Teilausführungen, Latenz jenseits 250 ms, Orderbuchimpact.** Fills sind binär und vollständig.
4. **Echtgeld-Governance.** Keine Steuerlogik, keine KYC-/Auszahlungsprüfung, keine Rechts-/Regulierungsprüfung.
5. **Benutzerverwaltung/Authentifizierung.** Loopback-only, keine Login-Schicht; MCP und Brücke sind unauthentifiziert.
6. **CI/CD, Packaging, Installer, Autostart.** Kein Remote, keine Pipeline, keine Releases.
7. **Log-Rotation, Metriken, Alerting, Backups.** Nur Dateilogging.
8. **Service Worker/Offline-PWA.**
9. **E2E- und UI-Tests.** Nur Unit-/Integrationstests.
10. **Datenbank-Migrationen.** SQLite-Schemata werden direkt angelegt/erweitert.

---

## 7. Test- und Qualitätslage

- **17 Testdateien**, 2.978 Zeilen, **127 Tests OK, 1 übersprungen**.
- Abgedeckt: Allokator, Live-Gate, API-Kompatibilität, Arbitrage, Binance-Katalog/-Buch/-Frames, Bitvavo, Coinbase, Kraken, MarketFeed, ModelAdvisor, ModelLab, Rollenprofile, Prompts, Optimizer, OrderBookLab, ProviderRegistry, Provider, Qualification, QuoteResearch.
- Nicht abgedeckt: Frontend-Verhalten, Desktop-Fenster, MCP-Transport im Detail, End-to-End-Paper-Lauf über einen längeren Zeitraum, Fehlerinjektion bei Börsenausfällen.
- `paper.py` wird nur noch von `tests/test_paper.py` verwendet – vermutlich Legacy-Code.
- Es gibt keine Coverage-Messung.

---

## 8. Dokumentation

| Datei | Inhalt |
|---|---|
| `README.md` | Einstieg, Betrieb, Grundregeln |
| `docs/AGENT_HANDOFF.md` | Übergabe an Agenten: PAPER_ONLY, laufende Jobs, Datenpfade |
| `docs/OPENCLAW.md` | MCP- und Rollen-Anbindung, Betrieb der Brücke |
| `docs/ML_LAB.md` | Trainings-, Experiment- und Schattenmodell-Ablauf |
| `docs/GITHUB_RESEARCH.md` | Recherche zu öffentlichen Repositories |
| `docs/ORDERBOOK_LAB.md` | Orderbuch-Experiment, ein BTC/EUR-Tag |
| `docs/VIDEO_RESEARCH.md` | 100 YouTube-Videos, 85 Transkripte, abgeleitete Tests |
| `docs/binance_evidence.md` | Forensik des Binance-Preisabstands vom 1. November |
| `docs/video_research_manifest.csv` | Videoliste mit IDs, Daten, Abrufstatus |

Die Dokumentation ist für ein Projekt dieser Größe ungewöhnlich gut: Sie trennt Betrieb, Forschung, Evidenz und Agentenregeln. Sie ist allerdings an einigen Stellen **historisch** (Zwei-Markt-Berichte) und nicht durchgängig versioniert.

---

## 9. Git-Historie und letzte Arbeiten

- Branch `main`, **kein Remote** – das Repository existiert nur lokal.
- Git-Identität repo-lokal: `Spreadwerk <spreadwerk@localhost>`.
- Letzter Commit `b01eaf3`: 9 Dateien, 510 Einfügungen, 38 Löschungen. Inhalt: WebView-Startfix, MCP-Endpunkt, OpenClaw-Brückenintegration, Rollenprofile, Tests.
- Die Historie ist chronologisch und thematisch sauber; es gibt keine Merge-Konflikte und keinen uncommitted Kerncode (abgesehen von Analyseartefakten).

---

## 10. Zentrale Befunde und Risiken

### 10.1 Ökonomie

- **Kein positiver Umlauf.** Weder Papierkonto noch Prüfkonto haben einen einzigen abgeschlossenen Zyklus.
- **Gebühren dominieren.** Auf den Standardbörsen Kraken und Coinbase summieren sich allein die Gebühren beider Seiten auf 140 bp; mit 5 bp Slippage pro Seite und 10 bp Nettopuffer liegt die Hürde bei rund 160 bp. Solche Spreads sind zwischen liquiden EUR-Börsen selten.
- **Der historische „Gewinn“ ist ein Ereignis, kein Edge.** 28.266 positive Signale entstanden fast ausschließlich am 1. November, als Binance nach einem Sicherheitsvorfall Auszahlungen ausgesetzt hatte. Die Kalibrierung war negativ. Das ist genau die Art von Schema, die in einem Backtest glänzt und im Normalbetrieb verschwindet.
- **Mikrokapital ist ein Killer.** 25 € Gesamtbudget, 5 € Mindestgegenwert, 20 € deploybar: Jede Order ist so klein, dass feste Kosten und Rundungen den Vorteil aufzehren.
- **Kein Rebalancing.** Selbst wenn ein Spread positiv wäre, verbraucht der erste Trade das Guthaben auf einer Seite. Ohne Transfer-/Rückhandelsmodell ist die Strategie nicht skalierbar.

### 10.2 ML

- **Label-Degeneration.** Das Live-Schattenmodell sieht fast nur HOLD; die Validierung hat ein einziges Label. Ein Modell, das immer HOLD sagt, ist nicht besser als eine Konstante.
- **Kein qualifizierter Walk-Forward.** Der letzte Bericht (13:36 UTC) testet nur BTC und ETH, `qualified=false`, Trefferquote 30,9–45,9 %. Die Strategie endet in allen sechs Folds bei 22,16–23,36 €, also unter dem Startkapital; im BTC-Bullenlauf 2023/24 stand −6,55 % gegen +68,80 % passives Halten. Ein neuer Lauf scheiterte am 18:08 am Staging-Lock.
- **Zu wenige Daten/Features.** 1.368 Samples und ein Tag Orderbuch sind für belastbare ML-Schlüsse zu wenig. Auch die LSTM-Research-Variante endet mit 21,74 € unter der passiven Baseline von 22,00 €.
- **KI-Latenz.** 44–63 s pro OpenClaw-Aufruf sind für Sekunden-Arbitrage ungeeignet. Die KI ist Kommentator, nicht Entscheider.
- **KI-Empfehlungen sind kein Regelwerk.** Der Trainer rät u. a. zu „Nachträglich echte Trade-Ausführung testen“ – das widerspricht PAPER_ONLY. Solche Vorschläge dürfen nie automatisch zu Code oder Orders werden.

### 10.3 Technik

- **`app.py` ist ein Monolith** (1.337 Zeilen) mit HTTP-Handler, State, Allokation, Gate, Provider-API und MCP. Das erschwert Tests und Änderungen.
- **Threads statt klarer Nebenläufigkeitsgrenzen.** Viele `daemon=True`-Threads, gemeinsame Locks, keine strukturierte Cancellation.
- **Keine Authentifizierung.** Loopback ist die einzige Schutzschicht. Wer den Port weiterleitet, exponiert Dashboard, MCP und Brücke.
- **Windows-Bindung.** DPAPI und WebView2 sind nicht portabel.
- **Legacy-Artefakte.** `paper.py`, `crypto_daily.json`, `data/openclaw/` (637 MB) und alte Proof-Dateien erhöhen die Angriffs- und Verwirrungsfläche.
- **Keine Observability.** Keine Metriken, kein Tracing, keine Alerting-Regeln; Fehler sieht man nur im Log oder Dashboard.

### 10.4 Betrieb

- **Research ist langsam und ressourcenintensiv.** Der aktuelle Lauf braucht ~20 Markttage, lädt 90 Archive und verarbeitet Millionen Updates. Ein Abbruch muss sauber aufgeräumt werden (Staging-Recovery existiert).
- **Kein Backup/Restore-Konzept** für `paper.db`, `qualification-v1.db` und Providerprofile.
- **Kein CI.** Tests laufen nur manuell.

---

## 11. Empfohlene nächste Schritte (priorisiert)

### P0 – Abschluss und Belastbarkeit der Evidenz

1. **Research-Lauf zu Ende laufen lassen** und den neuen Bericht prüfen: Sind außerhalb des 1. November positive Netto-Spreads übrig? Wenn nein, ist die Strategie in dieser Form widerlegt.
2. **Frischen Strategie-Lauf starten**, damit `training_ledger.jsonl` und ein aktuelles `crypto_daily.json` mit `venues_covered`/`cleanup` entstehen – **erst nach Abschluss oder kontrolliertem Stopp des Research-Laufs**, denn der exklusive Staging-Lock blockiert jeden parallelen Trainingslauf (genau daran scheiterte der Versuch um 18:08).
3. **Papierkonto weiterlaufen lassen**, aber die Bedingungen nicht künstlich lockern. Ziel ist eine ehrliche Stichprobe, keine Quote.
4. **Go/No-Go definieren:** ≥ 5 positive Umläufe netto, ≥ 3 verifizierte Trainingsläufe, ein walk-forward qualifizierter Markt, Drawdown < 5 %. Wenn das in einem festen Zeitraum nicht erreicht wird, Strategie verwerfen oder Parameter fundamental ändern.

### P1 – Modell und Ausführung realistischer machen

5. **Label-Definition reparieren.** Das Schattenmodell braucht balancierte Klassen (z. B. „positiver Spread nach Kosten“ statt „HOLD“) und eine Mindestmenge pro Klasse.
6. **Live-Samples persistieren**, damit Neustarts die Stichprobe nicht vernichten.
7. **Teilausführungen, Latenz und Orderbuchimpact** simulieren; mindestens eine Sensitivitätsanalyse für 250/500/1000 ms.
8. **Transfer-/Rebalancing-Modell** ergänzen: Wie lange dauert eine Übertragung, welche Gebühren fallen an, wie verändert sich die Bilanz?
9. **Gebührenrealismus:** Maker/Taker-Stufen, BNB-Rabatte, kontospezifische Fees.

### P2 – Technische Schulden

10. `app.py` in Module teilen (State, HTTP-API, Engine, MCP) und Handler-Tests ergänzen.
11. SQLite-Migrationen und Schema-Versionen einführen.
12. Strukturiertes Logging, Rotation, einfache Metriken (`/metrics`) und Alarm bei Feed-Ausfall.
13. CI mit Tests, `py_compile`, `node --check`; optional Coverage.
14. Legacy entfernen: `paper.py` prüfen, `data/openclaw/` auslagern, alte Proof-Artefakte archivieren.
15. Backup-Skript für DBs und Providerprofil.

### P3 – Produkt und Sicherheit

16. Authentifizierung oder zumindest Token-Schutz für Dashboard/MCP, falls je über Loopback hinaus betrieben.
17. Service Worker und Offline-Fähigkeit, falls PWA ernst gemeint ist.
18. E2E-Smoke-Test: Start → Feed → State → UI → Stop.
19. Echtgeld nur nach separater Rechts-/Steuerprüfung, API-Key-Härtung, Order-Limits, Kill-Switch-Test und Audit-Log. Der heutige Code ist dafür **nicht** ausgelegt.

---

## 12. Betriebshandbuch (Kurz)

```powershell
# Server starten
& .\.venv\Scripts\python.exe .\app.py

# Desktop-Fenster
& .\.venv\Scripts\python.exe .\desktop.py

# Tests
& .\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Syntaxprüfung Frontend
node --check static/app.js
node --check static/workbench.js

# ML-Umgebung
& .\.venv-ml\Scripts\python.exe .\strategy_lab.py --profile crypto_daily
& .\.venv-ml\Scripts\python.exe .\orderbook_lab.py
```

Wichtige Endpunkte:

- `GET /` – Dashboard
- `GET /api/state` – kompletter Zustand
- `GET /api/strategy` – Strategie-/Modellstatus
- `GET/POST /api/providers` – Providerverwaltung
- `POST /v1/chat/completions` – OpenAI-kompatible Brücke (Port 18790)
- `POST /mcp` – MCP (Streamable HTTP)

---

## 13. Ein-Satz-Fazit

**Spreadwerk ist ein sauber gebautes, ehrliches Forschungs- und Papierhandelssystem, das seine eigene Hypothese bislang nicht bestätigt hat: Es misst fünf Börsen zuverlässig, simuliert korrekt Kosten und Risiko, verweigert echte Orders konsequent – und liefert null Trades, null positive Umläufe, eine ML-Strategie unter dem Startkapital und einen historischen „Edge“, der sich als einmaliges Börsenereignis entpuppt. Der nächste sinnvolle Schritt ist keine neue Funktion, sondern ein harter, vorab definierter Go/No-Go-Test.**

---

## 14. Offene Fragen für ChatGPT

1. Ist die Strategie bei 25 € Kapital und 60–80 bp Gebühren überhaupt strukturell lebensfähig, oder müsste man zuerst Kapital, Börsen und Fee-Tier ändern?
2. Welche Mindestanforderungen an Evidenz (Anzahl Umläufe, Zeitraum, Konfidenz) sollte ein solches System erfüllen, bevor es als „funktionierend“ gilt?
3. Wie sollte man Label und Validierung für das Schattenmodell definieren, damit es nicht wieder nur HOLD lernt?
4. Welche Architektur wäre für eine spätere Echtgeld-Anbindung angemessen (Order-Manager, Reconciliation, Kill-Switch, Audit)?
5. Lohnt sich der Aufwand für fünf Börsen, oder wäre eine Tiefenanalyse auf zwei Börsen mit realistischer Ausführung sinnvoller?
