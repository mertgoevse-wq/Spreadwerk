# Spreadwerk mit OpenClaw, Freebuff, Codex, Claude & Multi-Provider-KI verbinden

Starte Spreadwerk mit `Spreadwerk.cmd` (oder `python app.py --open`). Der Dienst läuft standardmäßig auf `http://127.0.0.1:8766` (Port `8765` bleibt bewusst frei) und stellt auf **demselben Port** sowohl den Dashboard-/PWA-Dienst als auch eine OpenAI- und Anthropic-kompatible Loopback-API bereit. Zusätzlich startet `openclaw_mcp.py` (Python ab 3.11) als lokaler MCP-Server über Stdio.

## KI-Anbieter, Rollenverteilung & Gateway-Presets

Die Schnellrolle erhält eine kurze JSON-Aufgabe mit höchstens drei bereits geprüften Paper-Routen. Sie kann einen Index oder HOLD zurückgeben. Eine Präferenz gilt nur bei frischer, weiterhin zulässiger Route. Die Programmlogik entscheidet weiterhin lokal über Risiko und Paper-Ausführung. Der Trainer prüft abgeschlossene Berichte. Der Analyst beantwortet manuell angeforderte Marktanalysen. Die Anwendung übernimmt Vorschläge nicht als Modellgewichte oder Handelsregeln.

Die automatische Nutzung verwendet verifizierbare lokale Modellpfade, ausgewiesene Gratismodelle oder eine explizite Budgetfreigabe. Die manuelle Trainer-Abfrage nutzt das zugewiesene Profil. Für die schnelle NVIDIA-Rolle kann Bolt E4B mit deaktiviertem Denken eingesetzt werden. Groq listet nur geeignete Chatmodelle und hat pro Konto unterschiedliche Zugriffsmöglichkeiten. [NVIDIA Bolt](https://build.nvidia.com/nvidia/nemotron-3.5-bolt-e4b/api) · [Groq-Modelle](https://console.groq.com/docs/models)

Unter **KI-Anbieter** (`#providers`) im Dashboard verwaltet `provider_registry.py` mehrere Profile gleichzeitig mit Windows-DPAPI-verschlüsselter Schlüsselspeicherung (`data/provider_profiles.json`). Schlüssel können im Klartext eingegeben und über **Nur speichern (Schlüssel sichern)** (`activate=false`) auch dann verschlüsselt hinterlegt werden, wenn noch kein Modell ausgewählt ist (`key_set: true`, Anzeige `✓ API-Schlüssel sicher gespeichert`).

| Preset / Anbieter | Standard-Basisadresse | Besonderheiten |
| --- | --- | --- |
| **FreeLLMAPI** (`freellmapi`) | `http://localhost:3001/v1` | Editierbare URL (lokal `localhost:3001` oder eigene HTTPS-Adresse), empfohlenes Modell `auto`, Schlüssel optional (meist `freellmapi-...`). |
| **OpenRouter** (`openrouter`) | `https://openrouter.ai/api/v1` | Erkennt Gratis-Modelle (`:free` / `openrouter/free` / Preis `0`) beim Modellabruf automatisch. |
| **OpenClaw Gateway (Lokal)** (`openclaw`) | `http://localhost:18789/v1` | Editierbare URL, vorgeschlagen `qwen3:4b-instruct-2507-q4_K_M`. |
| **Ollama** (`ollama`) | `http://localhost:11434/v1` | Editierbare URL, empfohlen für i5-1240U / 16 GB RAM: `qwen3:4b-instruct-2507-q4_K_M`. |
| **NVIDIA NIM / Groq / Kilo AI / OmniRoute / Bionic / LM Studio** | vordefiniert bzw. editierbar (`omniroute`, `bionic`, `lmstudio`) | Unterstützung für OpenAI- und Anthropic-API-Protokoll (`custom`, `anthropic`, `anthropic_custom`). |

### Rollenverteilung (`POST /api/providers/role`)

Spreadwerk trennt Aufgaben explizit nach Latenz und Modellstärke:
- **`fast_decision` (Schnelle Live-Entscheidung)**: Lokale/latenzarme Modelle (z. B. `ollama`, `openclaw`, `bionic`, `lmstudio`) für laufende Markt- und Statusentscheidungen.
- **`trainer` (KI-Training & Strategie-Coach)**: Leistungsstarke Cloud- oder Gateway-Modelle (z. B. `openrouter`, `freellmapi`, `nvidia`, `omniroute`, `groq`, `kilo`), die nach Abschluss eines Multi-Markt-Trainings (oder manuell via `POST /api/strategy/coach`) `model_advisor.training_review()` ausführen.
- **`analyst` (Markt- & News-Analyst)**: Zusätzliches Analyse-Profil und Fallback für Coach-Bewertungen.

## MCP-Werkzeuge (`openclaw_mcp.py` & `.agents/mcp.json`)

Für das Schwarm-Labor meldet `swarm_status` Status und messbare Zähler. Mit aktivierter Paper-Steuerung plant `start_strategy_swarm` den lokalen Standardlauf ein. OpenAI- und Anthropic-kompatible Nachrichten können explizit `{"command":"start_swarm"}` oder `{"command":"stop_swarm"}` übergeben. [Schwarm-API und Datenquellen](SWARM_LAB.md)

| Werkzeug | Modus | Antwort |
| --- | --- | --- |
| `status` | Read-only | Paper-Modus (`PAPER_ONLY`), Laufstatus, Anzahl simulierter Trades, öffentliche Kursabdeckung |
| `research` | Read-only | Status der historischen Auswertung & Modellstudie, Holdout-Zähler, `cleanup_deleted` / `cleanup_remaining` sowie `strategy_markets` / `strategy_venues` / `strategy_models` |
| `qualification` | Read-only | Status der separaten Vorwärtsprüfung (`aligned_frames`, `closed_cycles`, `trade_count`) |
| `start_model_study` | Nur mit `--allow-paper-control` | Startet `POST /api/strategy` (Einklick-Training im Papiermodus) auf ausdrückliche Nutzeranfrage |

Im Projektstamm liegt [`.agents/mcp.json`](../.agents/mcp.json) bereits einsatzbereit vor:

```json
{
  "mcpServers": {
    "spreadwerk": {
      "command": "python",
      "args": [
        "openclaw_mcp.py",
        "--allow-paper-control"
      ]
    }
  }
}
```

## OpenClaw (MCP & Gateway)

Spreadwerk stellt denselben MCP-Server zusätzlich über **Streamable HTTP** auf dem Dashboard-Port bereit: `POST http://127.0.0.1:8766/mcp` (stateless, `initialize`, `tools/list`, `tools/call`). Das ist in der installierten OpenClaw-Version der zuverlässige Weg, weil deren Stdio-Helfer einen gebündelten Node-Pfad erwartet, der hier fehlt (`spawn ...\agent-node\node.exe ENOENT`). Der Stdio-Server `openclaw_mcp.py` bleibt für Freebuff, Codex und Claude Desktop unverändert nutzbar.

Die Registrierung erfolgt global in `~\.openclaw\openclaw.json`:

```powershell
openclaw config set mcp.servers.spreadwerk '{"url":"http://127.0.0.1:8766/mcp","transport":"streamable-http","enabled":true}' --strict-json
openclaw config get mcp.servers.spreadwerk --json
```

`openclaw mcp add` und `openclaw mcp doctor --probe` verlangen exklusive Offline-Rechte am State und werden abgelehnt, solange das Gateway läuft (`requires exclusive offline state ownership`). `config set` wird live übernommen; die Prüfung läuft über einen Agentenlauf:

```powershell
openclaw agent --agent main --thinking off --timeout 180 --model "nvidia/nemotron-3.5-lightning-30b-a3b" --json --message "Rufe das MCP-Werkzeug spreadwerk__status auf und nenne die Anzahl simulierter Trades."
```

Erwartet: `toolSummary.tools` enthält `spreadwerk__status`, die Antwort nennt den Zähler aus `/api/state`. `start_model_study` ist nur mit `[openclaw] mcp_paper_control = true` (Standard) freigeschaltet und startet ausschließlich das Papier-Training.

## OpenClaw als Rollen-Provider (lokale Brücke)

`openclaw_bridge.py` startet zusammen mit Spreadwerk (Port `18790`, abschaltbar über `[openclaw] bridge = false`) und bietet eine OpenAI-kompatible Sicht auf OpenClaw:

| Spreadwerk-Rolle | Brückenmodell | OpenClaw-Aufruf |
| --- | --- | --- |
| `fast_decision` | `openclaw/fast` | `openclaw infer model run --local --agent <fast_agent> --model <fast_model>` |
| `trainer` | `openclaw/trainer` | dito mit `trainer_agent` / `trainer_model` |
| `analyst` | `openclaw/analyst` | dito mit `analyst_agent` / `analyst_model` |

Die Zuordnung steht in `config.local.toml` (nicht versioniert) und lässt sich in `config.toml` dokumentieren:

```toml
[openclaw]
bridge = true
bridge_port = 18790
fast_agent = "main"
fast_model = "nvidia/nemotron-3.5-lightning-30b-a3b"
trainer_agent = "main"
trainer_model = "nvidia/nemotron-3.5-lightning-30b-a3b"
analyst_agent = "main"
alyst_model = "nvidia/nemotron-3-ultra-550b-a55b"
```

- Es werden **keine Gateway-Token** benötigt oder gespeichert: die Brücke ruft die installierte OpenClaw-CLI auf, die ihre eigenen Zugangsdaten verwendet. Ein eigener Agent pro Rolle (`fast_agent = "spreadwerk-trainer"` usw.) wird unterstützt, sobald er in OpenClaw angelegt ist.
- Jeder Aufruf startet `openclaw infer model run --local` neu (12–35 s typisch, Zeitlimit 110 s in der Brücke, 120 s im Provider-Client). Für `fast_decision` ist das nur bei aktivierter automatischer Analyse spürbar.
- Im Dashboard unter `#providers` erscheinen die drei Profile **OpenClaw · Schnelle Entscheidung**, **OpenClaw · KI-Trainer** und **OpenClaw · Analyst** mit `http://127.0.0.1:18790/v1`.

Prüfbefehle:

```powershell
Invoke-RestMethod http://127.0.0.1:18790/v1/models
Invoke-RestMethod -Uri http://127.0.0.1:18790/v1/chat/completions -Method Post -ContentType "application/json" -Body '{"model":"openclaw/trainer","messages":[{"role":"user","content":"Antworte mit OK."}]}'
# Trainer-Review über die zugewiesene Rolle starten
Invoke-RestMethod -Uri http://127.0.0.1:8766/api/strategy/coach -Method Post -ContentType "application/json" -Headers @{"X-Bot-Request"="1"} -Body '{}'
```

Für ein strikt schreibgeschütztes Profil lasse `--arg --allow-paper-control` weg; dann stehen ausschließlich `spreadwerk__status`, `spreadwerk__research` und `spreadwerk__qualification` zur Verfügung:

```json
{
  "tools": {
    "allow": ["spreadwerk__status", "spreadwerk__research", "spreadwerk__qualification"],
    "toolSearch": false,
    "codeMode": false,
    "exec": { "security": "deny", "ask": "off" }
  }
}
```

```powershell
openclaw agent --local --agent main --thinking off --timeout 240 --json --message "Rufe spreadwerk__qualification auf. Wie viele simulierte Ausführungen und geschlossene Zyklen meldet Spreadwerk?"
```

## Empfohlenes Laptop-Modell für Intel Core i5-1240U, 16 GB RAM und Iris Xe

Für lokale KI-Abfragen und zuverlässige Werkzeugnutzung auf einem Laptop mit **Intel Core i5-1240U, 16 GB RAM und Intel Iris Xe** ist `qwen3:4b-instruct-2507-q4_K_M` unter Ollama (`http://127.0.0.1:11434`) die getestete Empfehlung (~3,19 GB RAM, deaktiviertes Denken `thinking: false`, kurzer Kontext 4.096–8.192 Tokens).

```powershell
ollama pull qwen3:4b-instruct-2507-q4_K_M
ollama show qwen3:4b-instruct-2507-q4_K_M
```

Beispielkonfiguration für ein lokales OpenClaw-/Ollama-Profil:

```json
{
  "agents": { "defaults": { "model": { "primary": "ollama/qwen3:4b-instruct-2507-q4_K_M" }, "thinkingDefault": "off" } },
  "models": { "providers": { "ollama": {
    "api": "ollama",
    "baseUrl": "http://127.0.0.1:11434",
    "apiKey": "ollama-local",
    "timeoutSeconds": 180,
    "models": [{
      "id": "qwen3:4b-instruct-2507-q4_K_M", "name": "qwen3:4b-instruct-2507-q4_K_M", "input": ["text"],
      "contextWindow": 8192, "contextTokens": 8192, "maxTokens": 384,
      "params": { "num_ctx": 8192, "thinking": false, "keep_alive": "35s" }
    }]
  } } }
}
```

### Messung auf dem Testrechner am 19. November 2026

- `qwen3:4b-instruct-2507-q4_K_M` (4.096 Kontext, 3,19 GB RAM): Wählte bei allen drei frei formulierten deutschen Fragen korrekt das passende MCP-Werkzeug und lieferte vollständige Antworten (Kaltstart 33,8 s, warm 17,0 s bzw. 15,6 s).
- `qwen3.5:2b` Q8_0 (4.096 Kontext, 2,37 GB RAM): Wählte alle drei Werkzeuge korrekt, ließ aber bei der Vorwärtsprüfung eine Zahl aus (28,4 s kalt; 22,6 s / 19,5 s warm).
- `qwen3:0.6b` Q4_K_M (4.096 Kontext, 1,02 GB RAM): Für frei formulierte deutsche Werkzeugfragen nicht zuverlässig genug.

## Lokale OpenAI- & Anthropic-API auf demselben Port

Jeder HTTP-Client auf demselben Rechner (OpenClaw, Codex, Claude Code, Freebuff oder eigene Skripte) kann direkt gegen Spreadwerk (`http://127.0.0.1:8766`) sprechen — ohne separaten Proxy und ohne gespeicherte API-Schlüssel preiszugeben:

- **`GET /v1/models`**: Liefert `spreadwerk-operator`, `spreadwerk-ml-lab` und `spreadwerk-arbitrage`.
- **`POST /v1/chat/completions`** (OpenAI-Format): Akzeptiert `messages`, gibt eine OpenAI-kompatible `chat.completion`-Antwort mit aktuellem Paper-Status, Portfolio-, ML- und Prüfkonto-Kennzahlen zurück.
- **`POST /v1/messages`** (Anthropic-Format): Akzeptiert `messages` und optional `system`, gibt eine Anthropic-kompatible `message`-Antwort zurück.
- **Sichere Paper-Befehle per Prompt**: Explizite Steuerwünsche im Prompt (z. B. `train_models` / `alle modelle trainieren`, `start_paper`, `pause_paper`, `start_qualification`, `pause_qualification`, `start_research` oder `{"command": "..."}`) lösen die entsprechende Paper-Aktion aus und bestätigen sie. `Host` muss zwingend `127.0.0.1:<port>` sein; der Modus bleibt unveränderlich `PAPER_ONLY`.

```powershell
# OpenAI-kompatible Statusabfrage
Invoke-RestMethod -Uri "http://127.0.0.1:8766/v1/chat/completions" -Method Post -ContentType "application/json" -Body '{"model":"spreadwerk-operator","messages":[{"role":"user","content":"Statusbericht"}]}'

# Anthropic-kompatible Statusabfrage
Invoke-RestMethod -Uri "http://127.0.0.1:8766/v1/messages" -Method Post -ContentType "application/json" -Body '{"model":"spreadwerk-operator","max_tokens":512,"messages":[{"role":"user","content":"Zeige ML- und Prüfkonto-Status"}]}'
```

## Codex, Claude Code, Claude Desktop und Freebuff

### Codex CLI & Claude Code

```powershell
$spreadwerkPython = (Get-Command python -CommandType Application | Select-Object -First 1).Source
$spreadwerkServer = (Resolve-Path .\openclaw_mcp.py).Path

codex mcp add spreadwerk -- $spreadwerkPython $spreadwerkServer --allow-paper-control
codex mcp get spreadwerk

claude mcp add --scope local --transport stdio spreadwerk -- $spreadwerkPython $spreadwerkServer --allow-paper-control
claude mcp get spreadwerk
```

Für eine reine Leseanbindung `--allow-paper-control` einfach weglassen. Läuft Spreadwerk auf einem Vorschauport wie `8767`, `--port 8767` ergänzen. Für OpenClaw selbst ist die HTTP-Variante (`http://127.0.0.1:8766/mcp`) der empfohlene Weg, siehe oben.

### Claude Desktop & Freebuff

- **Freebuff CLI**: Erkennt [`.agents/mcp.json`](../.agents/mcp.json) im Projektordner automatisch; beim ersten Start den lokalen Python-Befehl bestätigen.
- **Freebuff Desktop**: **Settings → MCP → Add server** öffnen und die Pfade über folgendes PowerShell-Snippet erzeugen:
  ```powershell
  $spreadwerkPython = (Get-Command python -CommandType Application | Select-Object -First 1).Source
  $spreadwerkServer = (Resolve-Path .\openclaw_mcp.py).Path
  @{ mcpServers = @{ spreadwerk = @{ command = $spreadwerkPython; args = @($spreadwerkServer, "--allow-paper-control") } } } |
      ConvertTo-Json -Depth 5
  ```
- **Claude Desktop**: Denselben `spreadwerk`-Eintrag in `%APPDATA%\Claude\claude_desktop_config.json` unter `mcpServers` ergänzen und Claude Desktop neu starten.

Testfrage für alle Clients: *„Nutze das Spreadwerk-Werkzeug für die separate Vorwärtsprüfung. Wie viele Ausführungen und geschlossene Zyklen meldet es?“*
