"""OpenClaw runtime inspection and a real bridge probe.

The bridge in :mod:`openclaw_bridge` calls the OpenClaw CLI with ``--local`` and
therefore needs no gateway token. This module reports whether that CLI exists,
which version runs, whether the gateway service is loaded, and it can send one
real prompt through the bridge to prove the wiring end to end.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BRIDGE_PORT = 18_790
MODEL = "openclaw/fast"
MAX_RESPONSE = 2_000_000


class OpenClawError(Exception):
    """OpenClaw is missing or refused the request."""


def executable() -> str | None:
    for name in ("openclaw", "openclaw.exe", "openclaw.cmd"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _capture(args, *, timeout=60.0):
    exe = executable()
    if exe is None:
        raise OpenClawError("OpenClaw ist nicht installiert oder nicht im PATH.")
    try:
        completed = subprocess.run(
            [exe, *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise OpenClawError("OpenClaw hat das Zeitlimit überschritten.") from None
    except OSError:
        raise OpenClawError("OpenClaw konnte nicht gestartet werden.") from None
    return completed.returncode, completed.stdout or "", completed.stderr or ""


def version() -> str | None:
    try:
        code, out, _ = _capture(["--version"], timeout=30)
    except OpenClawError:
        return None
    text = out.strip().splitlines()[0] if out.strip() else ""
    return text if code == 0 and text else None


def gateway_status() -> dict:
    """Loaded state of the background gateway; never starts it."""
    try:
        code, out, _ = _capture(["gateway", "status", "--json"], timeout=60)
        payload = json.loads(out)
    except (OpenClawError, ValueError, RecursionError):
        return {"available": False}
    if code != 0 or not isinstance(payload, dict):
        return {"available": False}
    service = payload.get("service") if isinstance(payload.get("service"), dict) else {}
    config = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    return {
        "available": True,
        "version": (payload.get("cli") or {}).get("version"),
        "gateway_loaded": bool(service.get("loaded")),
        "config_path": (config.get("cli") or {}).get("path"),
        "config_valid": bool((config.get("cli") or {}).get("valid")),
    }


def _get(path, *, port=BRIDGE_PORT, timeout=10.0):
    request = Request(f"http://127.0.0.1:{port}{path}", headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE + 1)
    except HTTPError as exc:
        raise OpenClawError(f"Brücke antwortete mit HTTP {exc.code}.") from None
    except (URLError, TimeoutError, OSError):
        raise OpenClawError("Die Spreadwerk-OpenClaw-Brücke ist nicht erreichbar.") from None
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise OpenClawError("Die Brücke lieferte kein gültiges JSON.") from None


def bridge_models(*, port=BRIDGE_PORT) -> list:
    payload = _get("/v1/models", port=port)
    rows = payload.get("data") if isinstance(payload, dict) else None
    return sorted(row["id"] for row in rows or () if isinstance(row, dict) and isinstance(row.get("id"), str))


def bridge_chat(prompt: str, *, model=MODEL, port=BRIDGE_PORT, timeout=150.0) -> dict:
    if not isinstance(prompt, str) or not prompt.strip():
        raise OpenClawError("Leerer Prompt.")
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt[:8000]}]}).encode("utf-8")
    request = Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE + 1)
    except HTTPError as exc:
        raise OpenClawError(f"Brücke antwortete mit HTTP {exc.code}.") from None
    except (URLError, TimeoutError, OSError):
        raise OpenClawError("Die Brücke hat das Zeitlimit überschritten.") from None
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        raise OpenClawError("Die Brücke lieferte kein gültiges JSON.") from None
    choices = payload.get("choices") if isinstance(payload, dict) else None
    message = choices[0].get("message") if isinstance(choices, list) and choices else None
    text = message.get("content") if isinstance(message, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise OpenClawError("Die Brücke lieferte keine Antwort.")
    return {"model": model, "text": text.strip(), "paper_only": True, "order_permission": False}


def status(*, port=BRIDGE_PORT) -> dict:
    result = {"executable": executable(), "version": version(), **gateway_status()}
    try:
        result["bridge_models"] = bridge_models(port=port)
        result["bridge_available"] = True
    except OpenClawError as exc:
        result["bridge_available"] = False
        result["bridge_error"] = str(exc)
        result["bridge_models"] = []
    result["paper_only"] = True
    return result
