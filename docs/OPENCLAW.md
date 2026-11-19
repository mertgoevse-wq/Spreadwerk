# Spreadwerk mit OpenClaw und anderen MCP-Clients verbinden

Starte Spreadwerk mit `Spreadwerk.cmd`. Der Dienst läuft standardmäßig unter `http://127.0.0.1:8765`. Der MCP-Server `openclaw_mcp.py` verwendet Python ab 3.11 und wird vom jeweiligen Client als lokaler Prozess gestartet.

| Werkzeug | Antwort |
| --- | --- |
| `status` | Paper-Modus, Laufstatus, Anzahl simulierter Trades und öffentliche Kursabdeckung je Börse |
| `research` | Laufstatus der historischen Auswertung und Modellstudie sowie Kennzahlen aus dem gespeicherten Prüfzeitraum |
| `qualification` | Status der separaten Vorwärtsprüfung mit zeitlich passenden Kursen, Paper-Ausführungen und geschlossenen Zyklen |

Die drei Standardwerkzeuge arbeiten ohne Argumente und lesen ausschließlich `GET /api/state` über `127.0.0.1`. Ihre Ergebnisse enthalten fest vorgegebene Statuswerte und Zähler. Die historische Auswertung zählt theoretische Signale, die Vorwärtsprüfung zählt simulierte Ausführungen. Die Werkzeuge stehen lokal bereit. Bei einem Cloud-Modell kann der MCP-Client die übermittelten Kennzahlen an seinen Modellanbieter weiterreichen.

## OpenClaw

Die folgenden Befehle laufen in PowerShell im Spreadwerk-Ordner. Führe sie aus, wenn du den Server in dein aktives OpenClaw-Profil übernehmen möchtest.

```powershell
$spreadwerkPython = (Get-Command python -CommandType Application | Select-Object -First 1).Source
$spreadwerkServer = (Resolve-Path .\openclaw_mcp.py).Path
openclaw mcp add spreadwerk --command $spreadwerkPython --arg $spreadwerkServer --cwd $PWD.Path
openclaw mcp doctor spreadwerk --probe
```

OpenClaw registriert die drei Werkzeuge als `spreadwerk__status`, `spreadwerk__research` und `spreadwerk__qualification`. Für einen eigenen OpenClaw-Agenten, der ausschließlich Spreadwerk liest, gehören diese drei Namen in `tools.allow`. Die folgende Konfiguration ist für ein separates lokales Profil gedacht. Bei einem vorhandenen Profil nutze dessen Agent- und Tool-Einstellungen für den betreffenden Agenten. [OpenClaw MCP-Dokumentation](https://docs.openclaw.ai/tools/mcp) · [OpenClaw Tool-Richtlinien](https://docs.openclaw.ai/gateway/config-tools/tool-policy)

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

Wenn du zusätzlich den Modellstudien-Start freigeben möchtest, ergänze `--allow-paper-control` in `mcp.servers.spreadwerk.args` hinter dem Skriptpfad. In OpenClaw füge `spreadwerk__start_model_study` zur Zulassungsliste hinzu. Falls du `toolFilter.include` verwendest, ergänze dort `start_model_study`. Das Werkzeug übergibt den Start der historischen Modellstudie auf ausdrückliche Anfrage an Spreadwerk. Prüfe den Verlauf mit `research` oder im Dashboard.

Einmaliger Test im isolierten OpenClaw-Profil, mit laufendem Spreadwerk und lokal eingerichtetem Modell:

```powershell
openclaw agent --local --agent main --thinking off --timeout 240 --json --message "Rufe spreadwerk__qualification auf. Wie viele simulierte Ausführungen und geschlossene Zyklen meldet Spreadwerk?"
```

## Modell für Intel Core i5-1245U, 16 GB RAM und Iris Xe

Für gelegentliche Werkzeugabfragen ist `qwen3:4b-instruct-2507-q4_K_M` die getestete Wahl. Beginne mit einem kurzen Kontext und deaktiviertem Denken. Das senkt den Speicherbedarf und lässt mehr Spielraum für Windows und Spreadwerk. Der native Ollama-Anschluss von OpenClaw verwendet `http://127.0.0.1:11434`.

```powershell
ollama pull qwen3:4b-instruct-2507-q4_K_M
ollama show qwen3:4b-instruct-2507-q4_K_M
```

Konfiguration für ein separates Profil mit 8.192 Tokens Eingabekontext und kurzem Modell-Cache:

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

`ollama-local` ist der Platzhalter für den nativen lokalen Anschluss. `ollama ps` zeigt nach einem Modellaufruf den tatsächlichen Prozessor, die Kontextgröße und den Speicherbedarf. `qwen3:1.7b` benötigt weniger Platz auf der Festplatte. `qwen3.5:2b` kommt als weiterer Vergleichskandidat infrage. [Ollama-Konfiguration für OpenClaw](https://docs.openclaw.ai/providers/ollama/recipes) · [Qwen 3.5 in Ollama](https://ollama.com/library/qwen3.5:2b) · [Qwen 3-Modellgrößen in Ollama](https://ollama.com/library/qwen3/tags)

### Messung auf diesem Rechner am 19. November 2026

`qwen3:0.6b` Q4_K_M lief im nativen Ollama-Test mit 4.096 Tokens Kontext und rund 1,02 GB CPU-Speicher. Bei drei kurzen deutschen Fragen ohne explizite Werkzeugnamen wählte das Modell in keinem Fall eines der verfügbaren Werkzeuge. Mit genau einem angebotenen und ausdrücklich genannten Werkzeug lieferte es zwei echte Aufrufe. Der erste dauerte rund 8,9 Sekunden mit Modellstart, der zweite rund 2,1 Sekunden mit geladenem Modell. Für frei formulierte Abfragen fehlt diesem Modell damit die nötige Zuverlässigkeit.

OpenClaw 2026.11.5 führte mit demselben Modell bei ausdrücklich genanntem `spreadwerk__status` einen echten MCP-Aufruf am laufenden Dashboard aus. Ollama zeigte bei 8.192 Tokens Kontext 1,5 GB Modellbelegung und 100 % CPU. Der Agent-Lauf dauerte rund 74 Sekunden, der gesamte einmalige Start einschließlich OpenClaw-Initialisierung rund 179 Sekunden. Die Zeiten gelten für den ausgelasteten Rechner während dieses Tests.

`qwen3:4b-instruct-2507-q4_K_M` lief im direkten Ollama-Test mit 4.096 Tokens Kontext, 3,19 GB Modellbelegung und 100 % CPU. Bei denselben drei frei formulierten deutschen Fragen wählte es jeweils das passende MCP-Werkzeug und gab dessen Ergebnis korrekt wieder. Die vollständigen Antworten mit Werkzeugaufruf dauerten beim ersten Modellstart 33,8 Sekunden und bei geladenem Modell 17,0 beziehungsweise 15,6 Sekunden.

`qwen3.5:2b` Q8_0 benötigte bei 4.096 Tokens rund 2,37 GB CPU-Speicher und wählte alle drei Werkzeuge richtig. Zwei Antworten waren vollständig. Bei der Vorwärtsprüfung fehlte die Zahl der Ausführungen. Die vollständigen Aufrufe dauerten beim ersten Modellstart rund 28,4 Sekunden und bei geladenem Modell 22,6 beziehungsweise 19,5 Sekunden.

## Codex und Claude Code

Beide Clients starten dieselbe Python-Datei. Nutze die Befehle im Spreadwerk-Ordner.

```powershell
$spreadwerkPython = (Get-Command python -CommandType Application | Select-Object -First 1).Source
$spreadwerkServer = (Resolve-Path .\openclaw_mcp.py).Path

codex mcp add spreadwerk -- $spreadwerkPython $spreadwerkServer
codex mcp get spreadwerk

claude mcp add --scope local --transport stdio spreadwerk -- $spreadwerkPython $spreadwerkServer
claude mcp get spreadwerk
```

Codex CLI und die Codex-App teilen die MCP-Einstellungen. Claude Code mit `--scope local` speichert die Verbindung für deine Nutzung dieses Projektordners. [Codex MCP](https://developers.openai.com/codex/mcp) · [Claude Code MCP](https://code.claude.com/docs/en/mcp)

## Claude Desktop und Freebuff

Dieser PowerShell-Befehl erzeugt die Konfiguration mit den vollständigen Pfaden deines Rechners als JSON.

```powershell
$spreadwerkPython = (Get-Command python -CommandType Application | Select-Object -First 1).Source
$spreadwerkServer = (Resolve-Path .\openclaw_mcp.py).Path
@{ mcpServers = @{ spreadwerk = @{ command = $spreadwerkPython; args = @($spreadwerkServer) } } } |
    ConvertTo-Json -Depth 5
```

- **Claude Desktop**. Ergänze `spreadwerk` im vorhandenen `mcpServers`-Abschnitt von `%APPDATA%\Claude\claude_desktop_config.json`. Starte Claude Desktop anschließend vollständig neu. [MCP-Anleitung für Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers)
- **Freebuff Desktop**. Öffne **Settings → MCP → Add server**, füge das erzeugte JSON ein und prüfe den angezeigten Python-Pfad sowie die drei Werkzeuge bei der Freigabe. [Freebuff Desktop MCP](https://freebuff.com/perspectives/docs/add-an-mcp-server-in-freebuff-desktop-settings)
- **Freebuff CLI**. Speichere den Eintrag in `.agents/mcp.json` im Spreadwerk-Ordner und bestätige beim ersten Start den angezeigten lokalen Python-Befehl. Führe Freebuff aus diesem Ordner aus. [Freebuff CLI-Dokumentation](https://github.com/CodebuffAI/freebuff/blob/main/docs/agents-and-tools.md)

Ein kurzer Test im jeweiligen Client lautet „Nutze das Spreadwerk-Werkzeug für die separate Vorwärtsprüfung. Wie viele Ausführungen und geschlossene Zyklen meldet es?“

Bei der regulären Instanz auf Port 8765 genügt der Skriptpfad als einziges Argument. Für die getrennte Instanz auf Port 8766 verwende `[$spreadwerkServer, "--port", "8766"]` als Argumentliste. In einer JSON-Konfiguration wird `$spreadwerkServer` durch den absoluten Skriptpfad ersetzt. Die Befehle für Codex und Claude Code enden dann mit `$spreadwerkPython $spreadwerkServer --port 8766`.
