# Lokale KI: Ollama, OpenClaw und die Rollen im Bot-Netzwerk

Stand 20. November 2026. Gilt für den Laptop Dell Latitude 5530 (i5-1250U,
Iris Xe, 16 GB RAM, Windows 11) und den Datenordner `data`.

## Warum lokal koordinieren?

Ein lokales Modell hat drei Vorteile, die ein Online-Modell nicht hat:

1. **Kein Kontingent.** Der Koordinator läuft bei jedem Zyklus, auch nachts und
   nach einem HTTP 429 eines Free-Providers.
2. **Keine Datenabgabe.** Marktzustand, Drawdowns und offene Positionen bleiben
   auf dem Gerät. Google-Free-Tier darf Inhalte laut Preistabelle zum
   Produktverbessern verwenden; ein lokales Modell nicht.
3. **Kein Netzwerk in der Entscheidungsschleife.** Der Rat funktioniert weiter,
   wenn WLAN oder Provider ausfallen.

Deshalb ist die Rollenverteilung: **lokal koordiniert, online prüft.**

## Empfohlenes Modell und Quantisierung

| Zweck | Ollama-Tag | Quant | RAM ≈ | Tempo ≈ |
|---|---|---|---|---|
| Koordinator (Default) | `qwen3:4b-instruct-2507-q4_K_M` | Q4_K_M | 3,3–3,8 GB | 7–10 Tok/s |
| Schneller Fallback | `qwen3:1.7b-q4_K_M` | Q4_K_M | 2,1–2,5 GB | 14–19 Tok/s |
| Fine-Tuning-Experiment | `qwen3:0.6b` | Q4_K_M | 1,2–1,6 GB | 25–40 Tok/s |

**Warum Q4_K_M und nicht Q8_0?** Auf einer CPU wird jedes Gewicht pro Token aus
dem RAM gestreamt. Q8_0 verdoppelt die Dateigröße und halbiert praktisch das
Tempo, für einen Koordinator mit kurzen JSON-Antworten ohne erkennbaren Vorteil.

**Warum `-instruct-2507` und nicht `qwen3:4b`?** Die Basisvariante ist eine
Thinking-Variante. Bei 7–10 Tok/s kosten die Reasoning-Tokens 20–60 Sekunden pro
Entscheidung, ohne dass die Struktur besser wird. `-instruct-2507` antwortet
direkt und hält das JSON-Schema zuverlässiger.

**Kein 4B-LoRA auf dieser CPU.** bf16-Gewichte allein sind ~8 GB; mit
Aktivierungen und Optimizer-Zuständen ist 16 GB zu knapp, und CPU-Training
dauert Wochen. Für echtes Fine-Tuning zuerst Prompt + Schema + Few-Shot
ausschöpfen, dann `qwen3:0.6b` mit LoRA (r=8–16, max_len 512) oder 1.7B auf einer
gemieteten GPU trainieren, mergen und als Q4_K_M importieren. Ollama trainiert
nicht und lädt seit 0.34.1 keine LoRA-Adapter mehr.

Dauerhafte Einstellungen für 24/7:

```
OLLAMA_CONTEXT_LENGTH=4096
OLLAMA_NUM_PARALLEL=1
OLLAMA_MAX_LOADED_MODELS=1
OLLAMA_KEEP_ALIVE=-1
```

`num_ctx` nicht auf 32k stellen: der KV-Cache des 4B-Modells wäre dann ~4,5 GB.

## Rollen

| Rolle | Modell | Aufgabe | Orderrecht |
|---|---|---|---|
| Koordinator | Ollama 4B, lokal | Fokus, Reihenfolge, Zusatzauftrag je Rolle | nein |
| Research | Online-Free/Provider | Datenqualität, Marktbreite, Hypothesen | nein |
| Risiko | Online-Free/Provider | Drawdown, Kill-Linie, Korrelation | nein |
| Trainer | Online-Provider | Labels, Leakage, Modellgüte | nein |
| Kritiker | Online-Free/Provider | Gegenargument, schwächste Annahme | nein |

Der Koordinator liefert ausschließlich `focus`, `summary_de`, `risk_note` und je
Rolle eine `instruction`. Diese wird an den Prompt der Rolle angehängt. Fällt das
lokale Modell aus, läuft der Rat mit den vier Online-Rollen weiter und
protokolliert den Fehler. Der Mehrheitsentscheid bleibt beratend; der Autopilot
ist weiterhin die einzige ausführende Instanz.

## OpenClaw

`openclaw_bridge.py` stellt `http://127.0.0.1:18790/v1` bereit und ruft pro
Anfrage `openclaw infer model run --local --json --prompt ...` auf. Damit braucht
die Brücke **keinen Gateway-Token** und keinen laufenden Gateway-Dienst.

`openclaw_runtime.py` prüft read-only:

* ob die CLI im PATH liegt und welche Version läuft,
* ob der Gateway-Dienst geladen ist (`gateway status --json`),
* welche Rollenmodelle die Brücke anbietet,
* und sendet auf Wunsch einen echten Prompt durch die Brücke.

Ein Gateway-Start ist bewusst **nicht** automatisiert: Das Gateway hält einen
State-Lock, und ein zweiter Start kann die Companion-App blockieren. Für
unbeaufsichtigten Betrieb ist `openclaw gateway install` der vorgesehene Weg
(Windows Scheduled Task), für Einzelaufrufe genügt die CLI.

## Bedienung

```powershell
python tools/ai_stack.py --status                 # Ollama, Modelle, OpenClaw, Empfehlung
python tools/ai_stack.py --probe                  # echter lokaler Plan + echter OpenClaw-Aufruf
python tools/ai_stack.py --council                # echter Rat über die konfigurierten Provider
python tools/multi_quote_live.py --once --budget 100
python tools/walk_forward_all.py --limit 12 --folds 3
```

`tools/multi_quote_live.py` liest `GET /api/state` und führt pro Markt ein
kleines Papier-Ticket in `data/paper-multi-live.db` aus. Der Live-Stream führt
EUR-Märkte; USDT/USDC-Bestände entstehen, sobald ein Markt mit dieser Quote
tatsächlich im Stream auftaucht, und werden über die bestehende FX-Logik
umgetauscht.

## Grenzen

* Der Koordinator ist ein 4B-Modell auf einer 15-W-CPU. Er ordnet Aufgaben, er
  ist kein Marktmodell und keine Profitquelle.
* Die Kointegrationsprüfung in `pairs.py` ist eine dokumentierte Näherung
  (OLS, ADF-t, Half-Life). Sie ist strenger als der reine ADF-Test, ersetzt aber
  keine vollständige MacKinnon-Tabelle.
* Alle Ergebnisse sind Papier. Es gibt keine Börsenorder, keinen Hebel und keine
  Auszahlung. Die 5-Gate-Schleuse in `live_gate.py` bleibt unverändert.
