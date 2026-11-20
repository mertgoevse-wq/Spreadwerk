"""Local Ollama runtime and the coordinating role for Spreadwerk's bot council.

The local model never places orders. It only orders the agenda: which role
looks at what, which risk deserves attention and which experiment comes next.
Every field is validated against a closed schema before it reaches the council.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

HOST = "127.0.0.1"
PORT = 11_434
DEFAULT_MODEL = "qwen3:4b-instruct-2507-q4_K_M"
FAST_MODEL = "qwen3:1.7b-q4_K_M"
TINY_MODEL = "qwen3:0.6b"
MAX_RESPONSE = 4_000_000
ROLE_NAMES = ("research", "risk", "trainer", "critic")
FOCUS = ("train", "research", "risk", "execution", "idle")

COORDINATOR_SCHEMA = {
    "type": "object",
    "properties": {
        "focus": {"type": "string", "enum": list(FOCUS)},
        "summary_de": {"type": "string"},
        "risk_note": {"type": "string"},
        "roles": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "enum": list(ROLE_NAMES)},
                    "instruction": {"type": "string"},
                },
                "required": ["name", "instruction"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["focus", "summary_de", "risk_note", "roles"],
    "additionalProperties": False,
}


class LocalAIError(Exception):
    """The local model could not produce a usable answer."""


def base_url(host: str = HOST, port: int = PORT) -> str:
    return f"http://{host}:{port}"


def executable() -> str | None:
    return shutil.which("ollama") or shutil.which("ollama.exe")


def _request(path: str, *, payload=None, timeout=120.0, url=None):
    target = (url or base_url()) + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(target, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE + 1)
    except HTTPError as exc:
        raise LocalAIError(f"Ollama antwortete mit HTTP {exc.code}.") from None
    except (URLError, TimeoutError, OSError):
        raise LocalAIError("Ollama ist nicht erreichbar.") from None
    if len(raw) > MAX_RESPONSE:
        raise LocalAIError("Ollama-Antwort ist zu groß.")
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise LocalAIError("Ollama lieferte kein gültiges JSON.") from None


def running(timeout=1.5) -> bool:
    try:
        with socket.create_connection((HOST, PORT), timeout=timeout):
            return True
    except OSError:
        return False


def ensure_running(*, wait_seconds=30.0) -> bool:
    """Start ``ollama serve`` when the loopback port is closed."""
    if running():
        return True
    exe = executable()
    if exe is None:
        return False
    try:
        subprocess.Popen(
            [exe, "serve"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            close_fds=True,
        )
    except OSError:
        return False
    deadline = monotonic() + wait_seconds
    while monotonic() < deadline:
        if running():
            return True
        sleep(0.5)
    return running()


def models(*, url=None) -> list:
    payload = _request("/api/tags", timeout=10, url=url)
    tags = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(tags, list):
        return []
    return sorted(item["name"] for item in tags
                  if isinstance(item, dict) and isinstance(item.get("name"), str))


def loaded(*, url=None) -> list:
    try:
        payload = _request("/api/ps", timeout=10, url=url)
    except LocalAIError:
        return []
    rows = payload.get("models") if isinstance(payload, dict) else None
    return sorted(item["name"] for item in rows or ()
                  if isinstance(item, dict) and isinstance(item.get("name"), str))


def pull(model: str, *, timeout=1800.0) -> dict:
    if not isinstance(model, str) or not model or len(model) > 160:
        raise LocalAIError("Ungültiger Modellname.")
    payload = _request("/api/pull", payload={"model": model, "stream": False}, timeout=timeout)
    return payload if isinstance(payload, dict) else {}


def recommend_model(ram_gb: float = 16.0, *, cores: int = 12) -> dict:
    """Deterministic recommendation for a CPU-only laptop with the given RAM."""
    ram = float(ram_gb)
    if ram >= 32 and cores >= 12:
        model, note = "qwen3:8b", "Mehr RAM erlaubt 8B; langsamer, aber deutlich stärker."
    elif ram >= 12:
        model, note = DEFAULT_MODEL, "Bester Kompromiss aus JSON-Treue und Tempo auf 15-W-CPUs."
    else:
        model, note = "llama3.2:3b", "Wenig RAM: kleineres Modell mit kürzerem Kontext."
    return {
        "model": model,
        "fallback": FAST_MODEL,
        "tiny": TINY_MODEL,
        "quantization": "Q4_K_M",
        "context_tokens": 4096,
        "approximate_ram_gb": round(2.5 + 0.56 + 0.5, 2) if ram >= 12 else 3.0,
        "note": note,
        "reasoning": (
            "Q4_K_M statt Q8_0: CPU-Inferenz streamt jedes Gewicht aus dem RAM, "
            "doppelte Dateigröße halbiert fast das Tempo. Thinking-Varianten kosten "
            "bei 7-10 Tokens/s zu viele Sekunden pro Entscheidung."
        ),
        "paper_only": True,
    }


def chat_json(model, messages, schema, *, url=None, timeout=180.0, num_predict=320):
    """One structured, non-streaming Ollama turn validated against ``schema``."""
    if not isinstance(model, str) or not model or len(model) > 160:
        raise LocalAIError("Ungültiger Modellname.")
    if not isinstance(messages, list) or not messages:
        raise LocalAIError("Keine Nachrichten übergeben.")
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "format": schema,
        "keep_alive": "30m",
        "options": {"temperature": 0, "num_ctx": 4096, "num_predict": num_predict, "num_thread": 8},
    }
    raw = _request("/api/chat", payload=payload, timeout=timeout, url=url)
    message = raw.get("message") if isinstance(raw, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise LocalAIError("Das lokale Modell lieferte keine Antwort.")
    try:
        data = json.loads(content)
    except (ValueError, RecursionError):
        raise LocalAIError("Das lokale Modell lieferte kein gültiges JSON.") from None
    if not isinstance(data, dict):
        raise LocalAIError("Das lokale Modell lieferte kein JSON-Objekt.")
    return data


def _text(value, limit):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def validate_plan(data: dict) -> dict:
    if not isinstance(data, dict) or data.get("focus") not in FOCUS:
        raise LocalAIError("Ungültiger Fokus im Koordinationsplan.")
    roles, seen = [], set()
    raw_roles = data.get("roles")
    if not isinstance(raw_roles, list):
        raise LocalAIError("Ungültige Rollenliste im Koordinationsplan.")
    for item in raw_roles[:4]:
        if not isinstance(item, dict) or item.get("name") not in ROLE_NAMES:
            continue
        name = item["name"]
        if name in seen:
            continue
        seen.add(name)
        roles.append({"name": name, "instruction": _text(item.get("instruction"), 220)})
    if not roles:
        raise LocalAIError("Der Koordinationsplan enthält keine gültige Rolle.")
    return {
        "focus": data["focus"],
        "summary_de": _text(data.get("summary_de"), 400),
        "risk_note": _text(data.get("risk_note"), 300),
        "roles": roles,
        "model_kind": "local",
        "order_permission": False,
        "paper_only": True,
    }


SYSTEM_PROMPT = (
    "Du bist der lokale Koordinator eines Spielgeld-Trading-Labors. "
    "Du vergibst Aufgaben an vier Rollen (research, risk, trainer, critic) und "
    "benennst den wichtigsten nächsten Schritt. Du darfst niemals Orders, Hebel, "
    "Auszahlungen oder Echtgeld vorschlagen. Antworte ausschließlich im Schema, "
    "kurz, auf Deutsch, ohne Aufzählungszeichen."
)


class LocalCoordinator:
    """Thin, injectable wrapper so the council can run without a live model."""

    def __init__(self, model: str | None = None, *, url: str | None = None, timeout=180.0):
        self.model = model or DEFAULT_MODEL
        self.url = url
        self.timeout = timeout

    def status(self) -> dict:
        if not running():
            return {"available": False, "reason": "Ollama läuft nicht.", "model": self.model}
        try:
            tags = models(url=self.url)
        except LocalAIError as exc:
            return {"available": False, "reason": str(exc), "model": self.model}
        active_model = self.model
        if active_model not in tags and "spreadwerk-qwen:latest" in tags:
            active_model = "spreadwerk-qwen:latest"
        return {"available": active_model in tags, "model": active_model,
                "adapted_model": "spreadwerk-qwen:latest" if "spreadwerk-qwen:latest" in tags else "",
                "loaded": loaded(url=self.url), "models": tags,
                "order_permission": False, "paper_only": True}

    def plan(self, payload) -> dict:
        """Ask the local model for a validated coordination plan."""
        compact = json.dumps(payload, ensure_ascii=False, default=str)[:6000]
        data = chat_json(
            self.model,
            [{"role": "system", "content": SYSTEM_PROMPT},
             {"role": "user", "content": "Lage:\n" + compact}],
            COORDINATOR_SCHEMA,
            url=self.url,
            timeout=self.timeout,
        )
        plan = validate_plan(data)
        plan["coordinator"] = self.model
        return plan
