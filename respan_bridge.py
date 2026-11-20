"""In-process Respan Gateway on a loopback socket for Spreadwerk's model roles.

Spreadwerk's provider pipeline speaks OpenAI's HTTP API, so the gateway runs
inside the service and listens only on 127.0.0.1: its OpenAI-compatible
endpoint becomes one more provider preset ("respan"). Routing, fallbacks and
model aliases stay on the gateway side, while Spreadwerk keeps its paper-only
gates, its budget gate and its own key storage. This preset needs no key in
Spreadwerk: the gateway reads ``gateway.toml`` when it exists, otherwise the
provider environment keys (OPENAI_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY,
...). A missing package, a missing key and a busy port disable the preset; they
never stop the paper service.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

HOST = "127.0.0.1"
DEFAULT_PORT = 18_795
PROVIDER_KEYS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY")
LOG = logging.getLogger("spreadwerk.respan")


def _section(settings):
    section = settings.get("respan") if isinstance(settings, dict) else None
    return section if isinstance(section, dict) else {}


def _port(value) -> int | None:
    if type(value) is not int or not 1024 <= value <= 65535:
        return None
    return value


def base_url(port: int = DEFAULT_PORT) -> str:
    """The OpenAI-compatible address of the local gateway."""
    return f"http://{HOST}:{port}/v1"


def _config_path(value) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    path = Path(value.strip())
    return path if path.is_absolute() else Path.cwd() / path


class Bridge:
    """A running gateway listener; ``stop`` is safe to call twice."""

    def __init__(self, gateway, server):
        self.gateway = gateway
        self.server = server
        self.port = int(server.url.rsplit(":", 1)[-1])

    @property
    def base_url(self) -> str:
        return base_url(self.port)

    def models(self) -> list:
        try:
            return sorted(str(model["id"]) for model in self.gateway.models())
        except Exception:  # noqa: BLE001 - a status call must not fail the dashboard
            return []

    def snapshot(self) -> dict:
        return {"running": True, "port": self.port, "base_url": self.base_url,
                "models": self.models()}

    def stop(self) -> None:
        try:
            self.server.stop()
        finally:
            self.gateway.close()


def unavailable_reason(settings) -> str | None:
    """Why ``start`` finds no gateway; ``None`` when a start looks possible.

    Read-only: the dashboard asks on every ``/api/providers`` request, so the
    check only looks at the configuration and the environment.
    """
    section = _section(settings)
    if section.get("enabled", True) is False:
        return "In config.toml deaktiviert ([respan] enabled = false)."
    if _port(section.get("port", DEFAULT_PORT)) is None:
        return "Ungültiger Port in [respan]; erlaubt sind 1024 bis 65535."
    try:
        import respan_gateway  # noqa: F401
    except ImportError:
        return "Paket respan-gateway fehlt (pip install -r requirements.txt)."
    config = _config_path(section.get("config"))
    if config is not None:
        if not config.is_file():
            return f"Gateway-Konfiguration fehlt: {config.name}"
        return None
    if not any(os.environ.get(name) for name in PROVIDER_KEYS):
        return "Keine gateway.toml und kein Provider-Schlüssel in der Umgebung."
    return None


def start(settings) -> Bridge | None:
    """Start the gateway unless disabled, unconfigured or already served."""
    section = _section(settings)
    if section.get("enabled", True) is False:
        return None
    port = _port(section.get("port", DEFAULT_PORT))
    if port is None:
        LOG.warning("Ungültiger Respan-Gateway-Port; die Anbieter-Rolle bleibt deaktiviert.")
        return None
    try:
        import respan_gateway as rg
    except ImportError:
        LOG.warning("respan-gateway ist nicht installiert; die Anbieter-Rolle bleibt deaktiviert.")
        return None
    try:
        config = _config_path(section.get("config"))
        gateway = rg.Gateway.from_file(config) if config is not None else rg.Gateway()
        server = gateway.serve(host=HOST, port=port)
    except (rg.GatewayError, rg.ConfigError, OSError, ValueError):
        # No gateway.toml and no provider key, an unreadable config or a busy port.
        LOG.warning("Respan Gateway nicht gestartet (Konfiguration, Schlüssel oder Port %s).", port)
        return None
    LOG.info("Respan Gateway aktiv unter %s", base_url(port))
    return Bridge(gateway, server)