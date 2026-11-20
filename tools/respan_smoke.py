"""Probe the Respan Gateway through Spreadwerk's KI-Trainer workflow.

  python tools/respan_smoke.py --fixture
  python tools/respan_smoke.py --model openai/gpt-5-nano
  python tools/respan_smoke.py --model spreadwerk-trainer --config gateway.toml --port 18795

The call goes through model_advisor.training_review(), the same path the
dashboard coach uses. --fixture answers from a local OpenAI-compatible
stand-in, so no provider key is needed; every other mode spends the keys of
the gateway.toml or the provider environment. No tool here places an order.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import respan_bridge  # noqa: E402
from model_advisor import training_review  # noqa: E402
from providers import ProviderConfig, ProviderError  # noqa: E402

SAMPLE = {
    "run": {"markets": 6, "models": ["lightgbm", "lstm"], "net_bps": 14.2, "costs": "stress"},
    "walk_forward": {"windows": 3, "passed": 2},
    "account": {"equity_eur": 25.0, "drawdown_pct": 1.4, "mode": "PAPER_ONLY"},
}
REVIEW = {
    "verdict": "KEEP_PAPER",
    "summary": "Lokaler Fixture-Lauf: Walk-Forward hält nach Stresskosten, Drawdown bleibt klein.",
    "actions": ["Prüffenster beibehalten", "Nächsten Lauf mit Orderbuchdaten wiederholen"],
}


class FixtureModel(BaseHTTPRequestHandler):
    def do_GET(self):
        self._send({"object": "list", "data": [{"id": "fixture-chat", "object": "model"}]})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        self._send({
            "id": "chatcmpl-fixture",
            "object": "chat.completion",
            "created": 0,
            "model": "fixture-chat",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant",
                                     "content": json.dumps(REVIEW, ensure_ascii=False)}}],
        })

    def _send(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def fixture_gateway():
    """A gateway.toml whose alias reaches a local stand-in provider."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureModel)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    directory = TemporaryDirectory()
    path = Path(directory.name) / "gateway.toml"
    path.write_text(
        "[providers.fixture]\n"
        'formats = ["openai-chat"]\n'
        f'base_url = "http://127.0.0.1:{server.server_port}/v1"\n'
        "\n"
        '[routes."spreadwerk-trainer"]\n'
        'to = "fixture/fixture-chat"\n',
        encoding="utf-8",
    )
    return server, thread, directory, path


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fixture", action="store_true", help="lokaler Fixture-Provider statt echter Schlüssel")
    parser.add_argument("--model", default="", help="Modell oder Alias, das das Gateway bedient")
    parser.add_argument("--config", default="", help="Pfad zu einer gateway.toml")
    parser.add_argument("--port", type=int, default=None,
                        help=f"Port des Gateways (Standard {respan_bridge.DEFAULT_PORT}, mit --fixture frei gewählt)")
    args = parser.parse_args()
    if not args.fixture and not args.model:
        parser.error("Ohne --fixture wird --model benötigt (Modell oder Alias des Gateways).")

    fixture = fixture_gateway() if args.fixture else None
    port = args.port or (free_port() if fixture else respan_bridge.DEFAULT_PORT)
    settings = {"respan": {"port": port,
                           "config": str(fixture[3]) if fixture else args.config}}
    report = {"paper_only": True, "live_provider_request": fixture is None}
    bridge = respan_bridge.start(settings)
    try:
        if bridge is None:
            report["error"] = "Gateway nicht gestartet: gateway.toml, Provider-Schlüssel oder Port prüfen."
            return report
        report.update(bridge.snapshot())
        model = "spreadwerk-trainer" if fixture else args.model
        report["model"] = model
        report["review"] = training_review(
            ProviderConfig(bridge.base_url, model, timeout=120, preset="respan"), SAMPLE
        )
    except ProviderError as exc:
        report["error"] = str(exc)[:300]
    finally:
        if bridge is not None:
            bridge.stop()
        if fixture is not None:
            server, thread, directory, _ = fixture
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            directory.cleanup()
    return report


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
    raise SystemExit(0)