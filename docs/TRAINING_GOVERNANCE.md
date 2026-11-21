# Training, Statuswahrheit und Nachtraining

Stand 21. November 2026. Der Modus bleibt `PAPER_ONLY`. Kein Trainingslauf und
kein Nachtraining kann eine Order auslösen oder eine Risikoregel ändern.

## 1. Zwei Einstiege, ein Trainer

Der Übersichtsknopf „Alles trainieren“ startet jetzt den **Autopilot-Zyklus**
(`POST /api/autopilot`, `scope=everything`, `all_models=true`,
`wait_for_quotes=false`) mit Datenprüfung, Warmup, Volltraining, Validierung,
Research-Gates, Schwarm, Papiermodus, KI-Review, Aktivierung, Bereinigung und
Archiv-Tail. Der Knopf startet damit auch bei geschlossener Börse auf
Historien; die fortlaufenden Zyklen nutzen frische Quotes, sobald sie da sind.
Der Training-Tab startet weiterhin direkt `POST /api/training/suite`.

Beide Wege nutzen denselben Kindprozess `tools/train_all_models.py`; der
Autopilot orchestriert nur den größeren Zyklus und ersetzt den Trainer nicht.

Reihenfolge (Abhängigkeiten): FinBERT → LightGBM/LSTM/PPO → Orderbuch → Qwen →
KI-Trainer-Review.

```powershell
# kompletter Lauf
.\.venv\Scripts\python.exe -X utf8 tools\train_all_models.py --data-dir data --scope core --max-markets 5
# begrenzter, nachvollziehbarer Lauf
.\.venv\Scripts\python.exe -X utf8 tools\train_all_models.py --data-dir data\train-check `
  --scope core --max-markets 2 --steps lightgbm,lstm,ppo
```

## 2. Status je Job: trainiert, wiederverwendet, übersprungen, fehlgeschlagen

Jeder Schritt endet mit genau einem dieser Zustände und einem Grund:

| Status | Bedeutung |
|---|---|
| `trained` | In diesem Lauf neu trainiert/geschrieben. |
| `reused` | Geprüftes Artefakt unverändert übernommen (z. B. Orderbuchbericht). |
| `skipped` | Bewusst nicht ausgeführt oder kein Ergebnis für diesen Umfang. Grund Pflicht. |
| `failed` | Lauf fehlgeschlagen. Grund und Log-Tail werden gespeichert. |
| `probe_failed` | Qwen-Adaption gespeichert, Abschlussprobe lieferte kein gültiges JSON. |
| `complete` | Beratender Schritt ohne Modellgewichte (Trainer-Review). |

Zusätzlich hält der Zustand je Job `run_id`, `reason`, `artifact_path` und
`artifact_hash` (SHA-256, 16 Zeichen; bei Ordnern ein stabiler Manifest-Hash).
Die Datei ist `data/models/train_all_state.json`, das Protokoll
`data/models/suite_ledger.jsonl`. Jede Statusänderung wird dort mit UTC-Zeit
angehängt; `running` wird nicht als Ergebnis protokolliert.

**Gemessener Lauf** (`run_id 527dbb15de7b`, isolierter Ordner
`data/train-check-20261120`, Scope `core`, 2 Märkte, 2021-01-01 bis 2026-11-20):

| Job | Status | Artefakt-Hash |
|---|---|---|
| LightGBM | `trained` | `7797ac38799c585c` |
| LSTM | `trained` | `119f8eda25426291` |
| PPO | `trained` | `119f8eda25426291` |
| FinBERT, Orderbuch, Qwen, Review | `skipped` (nicht angefordert) | – |

Ergebnis: 2 Märkte, **0 qualifiziert**; LSTM 25,00 €, PPO 26,03 € (4,52 %
Drawdown). Das ist ein Backtest im 25-€-Simulator, kein ausgeführter Umlauf.
Der Lauf dauerte 76,56 s für den Modellschritt.

## 3. Doppelstart, Abbruch, Wiederanlauf

- **Im Dienst:** `request_suite_training` verweigert einen zweiten Start, solange
  der Kindprozess lebt.
- **Prozessübergreifend:** `data/models/train_all.lock` enthält `run_id` und PID.
  Ein lebender Halter blockiert jeden weiteren Lauf auf demselben Datenordner;
  eine Sperre mit totem PID wird übernommen. Die Sperre wird im `finally`
  freigegeben.
- **Abbruch:** „Training stoppen“ setzt ein Stoppflag, beendet den Prozessbaum
  und schreibt `status=stopped`. Ein Dienstende schreibt ebenfalls `stopped`.
- **Absturz/Neustart:** Meldet der Zustand `running`, aber die PID aus der Sperre
  lebt nicht, zeigt die API `aborted` mit Grund statt eines Phantomlaufs. Ein
  neuer Start ist sofort möglich.
- **Wiederanlauf:** Bereits abgeschlossene Schritte werden nicht erneut
  geladen, wenn der Lauf sie als `reused` erkennt (FinBERT-Bestand,
  Orderbuchbericht). Ein Wiederanlauf ist ein neuer Lauf mit neuer `run_id`.

## 4. Bot-Inventar (`bot_inventory.py`)

Der Trainings-Tab listet jeden Bot mit Anpassungsart und ehrlichem Status.

| Bot | Modul | Art | Trainierbar | Suite-Schritt |
|---|---|---|---|---|
| LightGBM | `strategy_lab.py` | Gewichte | ja | `lightgbm` |
| LSTM | `model_experiments.py` | Gewichte | ja | `lstm` |
| PPO | `model_experiments.py` | Gewichte | ja | `ppo` |
| FinBERT | `sentiment_worker.py` | Gewichte | ja | `finbert` |
| Orderbuch | `orderbook_lab.py` | Gewichte/Parameter | ja | `orderbook` |
| Qwen | `qwen_trainer.py` | Prompt-Adaption | ja (kein Gewichts-FT) | `qwen` |
| Strategie-Schwarm | `swarm_lab.py` | Parameter-Suche | ja (eigener Lauf) | – |
| Papier-Tick-Koordinator | `paper_live.py` | feste Regeln | nein | – |
| Papier-Arbitrage | `arbitrage.py` | Online-Kalibrierung | nein | – |
| Berater-Netzwerk | `bot_network.py` | feste Regeln | nein | – |
| Mikro-Kapital-Allokator | `allocator.py` | feste Regeln | nein | – |
| 5-Gate-Schleuse | `live_gate.py` | feste Regeln | nein | – |

Ein Bot mit festen Regeln wird nicht als „trainiert“ ausgewiesen, nur weil die
Suite lief.

## 5. Begrenztes Nachtraining (`tools/nightly_train.py`)

```powershell
# prüft nur, ob ein Lauf fällig wäre
.\.venv\Scripts\python.exe tools\nightly_train.py --data-dir data --dry-run
# begrenzter Lauf (Standard: lightgbm,lstm,ppo; max. 5 Märkte)
.\.venv\Scripts\python.exe tools\nightly_train.py --data-dir data --max-markets 5
```

Fällig ist ein Lauf, wenn

- keine eingefrorene Referenz existiert (erster Lauf),
- der Datenfingerabdruck (`data/models/crypto_daily.json`, Ledger,
  Reaktionslabels) von der Referenz abweicht, oder
- eine übergebene Drift `--drift-pct` die Schwelle (Standard 15 %) erreicht.

Mindestabstand: 24 Stunden seit dem letzten Lauf (`nightly_state.json`).

**Referenz und Vergleich:** `training_governance.freeze_reference` schreibt
`data/models/reference.json` einmalig (Daten-, Modell- und Config-Hashes). Ein
Kandidat wird nur mit echten Messwerten (`net_eur`, `max_drawdown_pct`,
`trades`) verglichen. Fehlt eine Messung, lautet das Urteil `inconclusive`.
Höherer Drawdown oder zu kleiner Nettozuwachs ergibt `keep_reference`. Auch
`candidate_better` schaltet **nichts** automatisch um; die Freigabe bleibt
manuell.

Der Nachtlauf ist **nicht** an einen Scheduler angeschlossen. Er ist ein
skriptbarer, begrenzter Job und muss bewusst gestartet oder in der
Windows-Aufgabenplanung eingetragen werden.

## 6. Update, Datensicherung, Schema, Rollback

**Update:** Dienst stoppen, `git pull` (oder Commit auschecken), Tests laufen
lassen, Dienst starten. Vor dem Stoppen prüfen: Port, Datenordner,
`data/.research-staging/research.lock`, laufende Suite.

**Sicherung:** Bei gestopptem Dienst `data/models/` und die SQLite-Dateien
kopieren (`data/backups/` ist bereits vorhanden). Die Modelle sind durch ihre
Hashes in `suite_ledger.jsonl` und `reference.json` identifizierbar.

**Schema-Kompatibilität:** Neu ist die Tabelle `funding` in
`paper-multi-live.db` und die Spalte `note`. Sie wird per `PRAGMA table_info`
und `ALTER TABLE ... ADD COLUMN` ergänzt; ältere Stände ignorieren die Spalte.
Ein Altkonto ohne Einzahlungseintrag erhält **eine** rekonstruierte Zeile
(`note=reconstructed_from_trades`) aus eigenen Trades; Salden und Positionen
werden nicht verändert. Das ist kein Nachschuss und kein Reset.

**Rollback:** Commit zurücknehmen, Dienst neu starten. Die eingefrorene
Referenz (`reference.json`) bleibt erhalten; Artefakte werden aus der Sicherung
zurückkopiert. Ein Rollback ändert keine Kontodaten. Ein Modellwechsel in der
Ausführung findet ohnehin nicht automatisch statt.

## 7. Grenzen

- Der Knopf trainiert Modelle und Inventar, aber keine Orderfreigabe.
- Ein `complete` der Suite ist kein Nachweis erfolgreicher Trainings; dafür
  zählen die Einzelstatus und ihre Gründe.
- Ohne gespeicherte Pro-Bar-Signale bleibt der faire Modellvergleich
  `INSUFFICIENT_EVIDENCE` (siehe [ENSEMBLE_AND_NEWS.md](ENSEMBLE_AND_NEWS.md)).
