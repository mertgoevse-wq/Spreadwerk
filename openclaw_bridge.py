"""Loopback OpenAI-compatible endpoint that maps Spreadwerk roles to OpenClaw models."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

HOST = "127.0.0.1"
DEFAULT_PORT = 18_790
MAX_BODY = 262_144
MAX_PROMPT = 24_000
MAX_MESSAGES = 64
MAX_CONCURRENT = 2
TIMEOUT_SECONDS = 110.0
ROLES = ("fast", "trainer", "analyst")
SAFE_AGENT = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
SAFE_MODEL = re.compile(r"[A-Za-z0-9_.:/-]{1,160}")
LOG = logging.getLogger("spreadwerk.openclaw")


class BridgeError(Exception):
    """OpenClaw did not produce a usable answer."""


def _section(settings):
    section = settings.get("openclaw") if isinstance(settings, dict) else None
    return section if isinstance(section, dict) else {}


def role_profiles(settings) -> dict:
    """Map the three Spreadwerk roles to OpenClaw agents and models."""
    section = _section(settings)
    profiles = {}
    for role in ROLES:
        agent = section.get(f"{role}_agent", "main")
        model = section.get(f"{role}_model", "")
        if not isinstance(agent, str) or not SAFE_AGENT.fullmatch(agent.strip()):
            agent = "main"
        if not isinstance(model, str) or not SAFE_MODEL.fullmatch(model.strip()):
            model = ""
        profiles[f"openclaw/{role}"] = {
            "role": role,
            "agent": agent.strip(),
            "model": model.strip(),
        }
    return profiles


def build_prompt(messages) -> str:
    """Flatten OpenAI-style messages into the single prompt OpenClaw accepts."""
    system = []
    dialog = []
    for message in messages:
        content = message["content"].strip()
        if not content:
            continue
        if message["role"] == "system":
            system.append(content)
        else:
            dialog.append(content)
    prompt = "\n\n".join(system + dialog)
    if not prompt:
        raise BridgeError("Die Anfrage enthält keine verwertbare Nachricht.")
    if len(prompt) > MAX_PROMPT:
        raise BridgeError("Die Anfrage ist zu lang für die lokale OpenClaw-Brücke.")
    return prompt


def openclaw_executable() -> str:
    for name in ("openclaw", "openclaw.exe", "openclaw.cmd"):
        found = shutil.which(name)
        if found:
            return found
    raise BridgeError("OpenClaw ist nicht installiert oder nicht im PATH verfügbar.")


def run_role(profile: dict, prompt: str) -> str:
    """Run one OpenClaw model turn and return its plain text."""
    command = [openclaw_executable(), "infer", "model", "run", "--local", "--json", "--prompt", prompt]
    if profile["agent"]:
        command += ["--agent", profile["agent"]]
    if profile["model"]:
        command += ["--model", profile["model"]]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SECONDS,
            creationflags=creation_flags,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise BridgeError("OpenClaw hat das Zeitlimit überschritten.") from None
    except OSError:
        raise BridgeError("OpenClaw konnte nicht gestartet werden.") from None
    raw = completed.stdout or ""
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            raise BridgeError("OpenClaw hat keine gültige Antwort geliefert.") from None
        try:
            payload = json.loads(raw[start:end + 1])
        except (ValueError, RecursionError):
            raise BridgeError("OpenClaw hat keine gültige Antwort geliefert.") from None
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise BridgeError("OpenClaw konnte die Anfrage nicht beantworten.")
    outputs = payload.get("outputs")
    if not isinstance(outputs, list) or not outputs or not isinstance(outputs[0], dict):
        raise BridgeError("OpenClaw hat keine Antwort erzeugt.")
    text = outputs[0].get("text")
    if not isinstance(text, str) or not text.strip():
        raise BridgeError("OpenClaw hat eine leere Antwort geliefert.")
    return text.strip()


def _valid_messages(value) -> list:
    if not isinstance(value, list) or not 0 < len(value) <= MAX_MESSAGES:
        raise BridgeError("Ungültige Nachrichtenliste.")
    cleaned = []
    total = 0
    for message in value:
        if (not isinstance(message, dict)
                or message.get("role") not in ("system", "user", "assistant")
                or not isinstance(message.get("content"), str)):
            raise BridgeError("Ungültige Nachricht.")
        total += len(message["content"])
        cleaned.append({"role": message["role"], "content": message["content"]})
    if total > MAX_PROMPT * 2:
        raise BridgeError("Die Anfrage ist zu lang.")
    return cleaned


class Handler(BaseHTTPRequestHandler):
    server_version = "SpreadwerkOpenClaw/1.0"

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, format, *args):
        pass

    def _reply(self, status: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def _error(self, status: int, message: str, kind: str = "invalid_request_error") -> None:
        self._reply(status, {"error": {"message": message, "type": kind}})

    def _authorized(self) -> bool:
        host = self.headers.get("Host")
        return host == f"{HOST}:{self.server.server_port}"

    def do_GET(self):
        if not self._authorized():
            self._error(403, "Nur lokaler Zugriff.", "forbidden")
        elif self.path == "/v1/models":
            self._reply(200, {
                "object": "list",
                "data": [
                    {"id": model, "object": "model", "owned_by": "openclaw"}
                    for model in self.server.profiles
                ],
            })
        else:
            self._error(404, "Nicht vorhanden.", "not_found")

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 0 < length <= MAX_BODY:
            raise BridgeError("Ungültige Anfragegröße.")
        try:
            return json.loads(self.rfile.read(length))
        except (ValueError, TimeoutError, RecursionError):
            raise BridgeError("Ungültiger JSON-Inhalt.") from None

    def do_POST(self):
        if not self._authorized():
            self._error(403, "Nur lokaler Zugriff.", "forbidden")
            return
        if self.path != "/v1/chat/completions":
            self._error(404, "Nicht vorhanden.", "not_found")
            return
        try:
            body = self._body()
            if not isinstance(body, dict):
                raise BridgeError("Ungültiger JSON-Inhalt.")
            model = body.get("model")
            profile = self.server.profiles.get(model)
            if profile is None:
                raise BridgeError("Unbekanntes OpenClaw-Rollenmodell.")
            prompt = build_prompt(_valid_messages(body.get("messages")))
        except BridgeError as exc:
            self._error(400, str(exc))
            return
        if not self.server.slots.acquire(blocking=False):
            self._error(429, "OpenClaw verarbeitet bereits Anfragen.", "rate_limit_error")
            return
        started = time.monotonic()
        try:
            text = run_role(profile, prompt)
        except BridgeError as exc:
            LOG.warning("OpenClaw-Rolle %s fehlgeschlagen: %s", profile["role"], exc)
            self._error(502, str(exc), "api_error")
            return
        finally:
            self.server.slots.release()
        LOG.info("OpenClaw-Rolle %s in %.1fs beantwortet", profile["role"], time.monotonic() - started)
        self._reply(200, {
            "id": f"chatcmpl-{uuid4().hex}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                         "finish_reason": "stop"}],
        })


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"


class Bridge:
    def __init__(self, server, worker):
        self.server = server
        self.worker = worker

    @property
    def port(self) -> int:
        return self.server.server_port

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(timeout=5)


def start(settings) -> Bridge | None:
    """Start the bridge unless disabled; a busy port means another instance serves it."""
    section = _section(settings)
    if section.get("bridge", True) is False:
        return None
    port = section.get("bridge_port", DEFAULT_PORT)
    if type(port) is not int or not 1024 <= port <= 65535:
        LOG.warning("Ungültiger Bridge-Port; OpenClaw-Rollen bleiben deaktiviert.")
        return None
    try:
        server = Server((HOST, port), Handler)
    except OSError:
        LOG.warning("OpenClaw-Brücke konnte Port %s nicht belegen (bereits aktiv?).", port)
        return None
    server.profiles = role_profiles(settings)
    server.slots = threading.BoundedSemaphore(MAX_CONCURRENT)
    worker = threading.Thread(target=server.serve_forever, name="openclaw-bridge", daemon=True)
    worker.start()
    LOG.info("OpenClaw-Brücke aktiv unter http://%s:%s/v1", HOST, server.server_port)
    return Bridge(server, worker)
