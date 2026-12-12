"""Spreadwerk's loopback dashboard and paper trading coordinator."""
import argparse
import gzip
import inspect
import json
import logging
import os
import re
import shutil
import sqlite3
import time
import tomllib
import webbrowser
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from math import isfinite
from pathlib import Path
from threading import Event, RLock, Thread, Timer
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen
from uuid import uuid4

from allocator import compute_allocation
from arbitrage import WATCH_FEES_BPS, PaperArbitrage
import broad_universe
import heartbeat
from demo_mode import DemoFeed
from autopilot import Autopilot
import local_ai
import openclaw_bridge
import openclaw_mcp
import respan_bridge
from global_markets import WorldMarkets
from live_gate import LiveGate
from market import VENUES, MarketFeed
from model_advisor import advice, select_paper_route, training_review
from model_services import ModelServices
from paper_live import PaperLive
from forward_refresh import ForwardRefresh
from provider_registry import VALID_ROLES, ProviderRegistry
from preregistration import status as registration_status
from providers import ProviderConfig, ProviderError, automatic_inference_policy, verified_free_inference
from qualification import Qualification
from research import recover_research_staging, run_research
from version import RELEASE_NAME, __version__, version_info

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
STATIC = {
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/icon.ico": ("icon.ico", "image/x-icon"),
    "/icon-16.png": ("icon-16.png", "image/png"),
    "/icon-32.png": ("icon-32.png", "image/png"),
    "/icon-180.png": ("icon-180.png", "image/png"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-256.png": ("icon-256.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/theme.css": ("theme.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/workbench.js": ("workbench.js", "text/javascript"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
}
AGENT_MODELS = (
    {"id": "spreadwerk-operator", "object": "model", "owned_by": "spreadwerk"},
    {"id": "spreadwerk-ml-lab", "object": "model", "owned_by": "spreadwerk"},
    {"id": "spreadwerk-arbitrage", "object": "model", "owned_by": "spreadwerk"},
)
_AGENT_COMMANDS = {
    "start_paper": ("/api/run", {"running": True}),
    "pause_paper": ("/api/run", {"running": False}),
    "start_qualification": ("/api/qualification", {"running": True}),
    "pause_qualification": ("/api/qualification", {"running": False}),
    "start_research": ("/api/research", {}),
    "start_autopilot": ("/api/autopilot", {"action": "start"}),
    "stop_autopilot": ("/api/autopilot", {"action": "stop"}),
    "start_swarm": ("/api/swarm", {"action": "start"}),
    "stop_swarm": ("/api/swarm", {"action": "cancel"}),
}
_AGENT_COMMAND_RE = re.compile(
    r"\b(train_models|start_paper|pause_paper|start_qualification|pause_qualification|start_research|"
    r"start_autopilot|stop_autopilot|start_swarm|stop_swarm)\b"
)
_STRATEGY_SCOPES = {"core", "all_markets", "orderbook", "full_history"}
_AUTOPILOT_SCOPES = _STRATEGY_SCOPES | {"everything"}
LOG = logging.getLogger("spreadwerk")
REPORT_FIELDS = ("timestamp", "message", "evidence", "markets", "observations", "training_rows",
                 "holdout_rows", "training_dates", "holdout_dates", "holdout_signals",
                 "holdout_positive_after_delay", "processed_updates", "cleanup", "scope",
                 "persisted", "holdout_ready")


def numeric(value, minimum, maximum, label):
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise ValueError(f"{label} muss zwischen {minimum} und {maximum} liegen")
    return value


def ai_config(settings):
    label = settings.get("provider", "off")
    interval = numeric(settings.get("interval_seconds", 60), 15, 3600, "KI-Intervall")
    if label == "off":
        return label, None, interval
    model = settings.get("model", "").strip()
    base = settings.get("base_url", "").strip()
    key = settings.get("api_key_env", "").strip() or None
    if label not in {"ollama", "bionic", "lmstudio", "nvidia", "custom"} or not model:
        raise ValueError("KI-Provider und Modellname in config.toml prüfen")
    if key and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ValueError("api_key_env muss der Name einer Umgebungsvariablen sein")
    timeout = numeric(settings.get("timeout_seconds", 45), 1, 120, "KI-Zeitlimit")
    if label == "ollama" and not base and not key:
        return label, ProviderConfig.ollama(model, timeout), interval
    if label == "nvidia" and not base:
        return label, ProviderConfig.nvidia(model, key or "NVIDIA_API_KEY", timeout), interval
    base = base or {"bionic": "http://127.0.0.1:1234/v1",
                    "lmstudio": "http://127.0.0.1:1234/v1",
                    "ollama": "http://127.0.0.1:11434/v1"}.get(label, "")
    if not base:
        raise ValueError("Für einen eigenen KI-Provider ist eine /v1-Basisadresse erforderlich")
    return label, ProviderConfig.custom(base, model, key, timeout), interval


def load_settings(path):
    if path:
        with path.open("rb") as file:
            return tomllib.load(file)
    with (ROOT / "config.toml").open("rb") as file:
        settings = tomllib.load(file)
    local = ROOT / "config.local.toml"
    if local.is_file():
        with local.open("rb") as file:
            overrides = tomllib.load(file)
        paper = dict(overrides.get("paper", {}))
        settings["paper"]["fee_bps"].update(paper.pop("fee_bps", {}))
        settings["paper"].update(paper)
        settings["ai"].update(overrides.get("ai", {}))
        settings["openclaw"] = {**settings.get("openclaw", {}), **overrides.get("openclaw", {})}
        settings["respan"] = {**settings.get("respan", {}), **overrides.get("respan", {})}
    return settings


def open_running_dashboard(url):
    try:
        with urlopen(url + "/api/health", timeout=0.5) as response:
            state = json.load(response)
        if state.get("app") == "spreadwerk" and state.get("mode") == "PAPER_ONLY":
            webbrowser.open(url)
            return True
    except (URLError, OSError, ValueError, AttributeError):
        pass
    return False


def available_sample_day():
    day = (datetime.now(UTC) - timedelta(hours=5, days=1)).date()
    return day.replace(day=1).isoformat()


def _extract_message_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part["text"]
            for part in content
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str)
        )
    return ""


def _parse_agent_command(text):
    decoder = json.JSONDecoder()
    checked = 0
    for idx, char in enumerate(text):
        if char != "{":
            continue
        checked += 1
        if checked > 16:
            break
        try:
            payload, _ = decoder.raw_decode(text, idx)
        except ValueError:
            continue
        if isinstance(payload, dict) and "command" in payload:
            cmd = payload.get("command")
            if cmd == "train_models":
                scope = payload.get("scope", "all_markets")
                all_models = payload.get("all_models", True)
                if scope not in _STRATEGY_SCOPES or type(all_models) is not bool:
                    return ("invalid", str(cmd), None)
                return ("train_models", "/api/strategy", {"scope": scope, "all_models": all_models})
            if isinstance(cmd, str) and cmd in _AGENT_COMMANDS:
                path, args = _AGENT_COMMANDS[cmd]
                return (cmd, path, dict(args))
            return ("unsupported", str(cmd), None)

    lowered = text.casefold()
    match = _AGENT_COMMAND_RE.search(lowered)
    if match:
        cmd = match.group(1)
        if cmd == "train_models":
            return ("train_models", "/api/strategy", {"scope": "all_markets", "all_models": True})
        path, args = _AGENT_COMMANDS[cmd]
        return (cmd, path, dict(args))
    if "alle modelle trainieren" in lowered or "alle ki-modelle trainieren" in lowered:
        return ("train_models", "/api/strategy", {"scope": "all_markets", "all_models": True})
    return None


def _iso(moment=None):
    """UTC timestamp for a POSIX time, or ``None``."""
    if not isinstance(moment, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(float(moment), UTC).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return None


def _finite_or_none(value, digits=None):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value):
        return round(float(value), digits) if digits is not None else float(value)
    return None


class Application:
    def __init__(self, data_dir, settings, running=False, *, feed=None, offline=False):
        self.data_dir = data_dir
        self.settings = settings
        self.offline = bool(offline)
        self.started_at = None
        self.last_loop_at = None
        self._heartbeat_at = 0.0
        self._health_cache = (0.0, None)
        self.bridge = None
        self.gateway = None
        self.models = ModelServices(data_dir)
        self.world = WorldMarkets(data_dir)
        self.lock = RLock()
        self.shutdown_event = Event()
        self.feed = feed if feed is not None else MarketFeed()
        paper_config = settings.get("paper", {}) if isinstance(settings, dict) else {}
        micro_config = settings.get("microtrade") if isinstance(settings, dict) else None
        self.paper_live = PaperLive(
            data_dir,
            budget_eur=float(paper_config.get("capital_eur", 250.0)),
            max_positions=200,
            max_share=0.005,
            quotes=lambda: list(self.frame.get("quotes") or ()),
            microtrade=micro_config if isinstance(micro_config, dict) else None,
        )
        self.frame = {"quotes": [], "venues": {}}
        self.scan_fees = dict(WATCH_FEES_BPS)
        self.running = running
        self.revision = 0
        self._snapshot_cache = None
        self._snapshot_at = 0.0
        self._snapshot_rev = -1
        self._dashboard_report = (None, None)
        self._basket_report = (None, None)
        self.error = None
        self.last_complete_feed = time.monotonic()
        paper = settings.get("paper", {})
        fees = paper.get("fee_bps", {"Kraken": 80, "Coinbase": 60})
        if set(fees) != {"Kraken", "Coinbase"}:
            raise ValueError("Für die Simulation sind die Gebühren für Kraken und Coinbase nötig")
        for name, rate in fees.items():
            numeric(rate, 0, 1000, f"Gebühr {name}")
        self.scan_fees.update(fees)
        seed = paper.get("seed_symbol", "BTC")
        if seed not in {"BTC", "ETH", "SOL", "XRP", "LINK"}:
            raise ValueError("seed_symbol muss BTC, ETH, SOL, XRP oder LINK sein")
        self.account = PaperArbitrage(
            data_dir / "paper.db", fees, seed_symbol=seed, seed_venue=paper.get("seed_venue", "Coinbase"),
            capital_eur=numeric(paper.get("capital_eur", 25), 25, 1_000_000, "Spielgeld"),
            slippage_bps=numeric(paper.get("slippage_bps", 5), 0, 500, "Slippage"),
            min_net_bps=numeric(paper.get("min_net_bps", 10), 1, 1000, "Nettopuffer"),
        )
        self.models.basket_budget = float(self.account.capital)
        self.qualification_error = None
        try:
            self.qualification = Qualification(data_dir / "qualification-v1.db")
        except (ValueError, sqlite3.Error):
            LOG.exception("Paper-Prüfkonto konnte nicht geöffnet werden")
            self.qualification = None
            self.qualification_error = "Paper-Prüfkonto konnte nicht geöffnet werden."
        label, self.provider, self.ai_interval = ai_config(settings.get("ai", {}))
        self.configured_ai = label, self.provider
        self.live_gate = LiveGate(data_dir)
        self.providers = ProviderRegistry(data_dir)
        fast_label, fast_provider = self.providers.role_config("fast_decision")
        if fast_provider is None:
            fast_label, fast_provider = self.providers.active_config()
        if fast_provider:
            label, self.provider = fast_label, fast_provider
        self.next_ai = 0.0
        self.last_ai_signal = None
        self.last_ai_sample = 0.0
        self._trainer_review_running = False
        self.ai = dict(
            status="idle",
            configured=self.provider is not None,
            provider=label,
            model=self.provider.model if self.provider else None,
            automatic=False,
            message="Bereit zur Analyse" if self.provider else "Wähle einen Anbieter im Dashboard.",
            roles=self._role_summary(),
            analyst_configured=self.providers.role_config("analyst", assigned_only=True)[1] is not None,
            trainer_review=self._load_trainer_review(),
        )
        self.models.on_history_complete = self._on_training_complete
        self.research = dict(status="idle", message="Historische Auswertung starten.")
        self.research_thread = None
        self.research_cancel = Event()
        self.optimizer = {"enabled": False, "scope": "recent", "last_sample": None}
        self.next_research_check = 0.0
        try:
            prefs = json.loads((data_dir / "optimizer.json").read_text(encoding="utf-8"))
            if prefs["scope"] in {"recent", "archive", "all"}:
                self.optimizer.update(enabled=prefs["enabled"] is True, scope=prefs["scope"],
                                      last_sample=prefs.get("last_sample"))
        except (OSError, ValueError, TypeError, KeyError):
            pass
        if self.optimizer["enabled"] and self.provider:
            self.ai["automatic"] = True
        try:
            report = json.loads((data_dir / "research_report.json").read_text(encoding="utf-8"))
            self.research = dict(status="complete", message=report["message"],
                                 report=self._report_summary(report))
            attested = report.get("cleanup")
            if attested and report.get("scope"):
                dates = report["training_dates"] + report["holdout_dates"]
                total = report["scope"]["planned_market_days"]
                self.research["progress"] = {
                    "phase": "complete", "percent": 100, "completed": total, "total": total,
                    "processed_rows": report["observations"],
                    "processed_updates": self.research["report"].get("processed_updates"),
                    "from_date": dates[0], "to_date": dates[-1], "cleanup": attested,
                }
            self.account.load_historical_buffers(report)
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            pass
        try:
            recovery = recover_research_staging(data_dir)
            if recovery["recovered"] or not recovery["verified"]:
                self.research["startup_cleanup"] = recovery
        except (OSError, RuntimeError):
            LOG.warning("Wiederherstellung der temporären Kursdateien derzeit nicht möglich")
        self.autopilot = Autopilot(self)
        self.forward = ForwardRefresh(data_dir)
        try:
            self.registration = registration_status(data_dir,
                                                    settings_path=ROOT / "config.toml")
        except (OSError, ValueError, TypeError):
            LOG.exception("Vorab-Registrierung konnte nicht gelesen werden")
            self.registration = {"registered": False, "reason": "nicht lesbar"}

    def health(self):
        """Small status payload for probes, the dashboard and ``tools/ops.py``.

        Cached for two seconds: the desktop and the watchdog poll it often and
        neither should touch SQLite just to see that the process is alive.
        """
        moment = time.time()
        cached_at, cached = self._health_cache
        if cached is not None and moment - cached_at < 2.0:
            return dict(cached)
        beat = heartbeat.read(self.data_dir)
        last_loop = self.last_loop_at or (beat.get("last_loop_at") if beat else None)
        try:
            # Recompute, so a config edit shows up without a restart.
            self.registration = registration_status(self.data_dir,
                                                    settings_path=ROOT / "config.toml")
        except (OSError, ValueError, TypeError):
            pass
        try:
            free_mb = round(shutil.disk_usage(str(self.data_dir)).free / (1024 ** 2), 1)
        except OSError:
            free_mb = None
        payload = {
            "app": "spreadwerk",
            "mode": "PAPER_ONLY",
            "paper_only": True,
            "order_permission": False,
            **version_info(),
            "data_dir": str(self.data_dir),
            "demo": bool(self.offline),
            "pid": os.getpid(),
            "started_at": _iso(self.started_at),
            "uptime_s": round(moment - self.started_at, 1) if self.started_at else 0.0,
            "last_tick": _iso(last_loop),
            "last_tick_age_s": round(max(0.0, moment - last_loop), 1) if last_loop else None,
            "paper_running": self.paper_live.running,
            "paper_mode": "MICROTRADE" if self.paper_live.microtrade.active else "TICKETS",
            "paper_last_tick": _iso(self.paper_live.last_tick),
            "database_ok": (self.data_dir / "paper-multi-live.db").exists(),
            "disk_free_mb": free_mb,
            "registration": self.registration,
            "error": self.error,
        }
        self._health_cache = (moment, payload)
        return dict(payload)

    def start(self):
        self.started_at = time.time()
        if not self.offline:
            self.bridge = openclaw_bridge.start(self.settings)
            self.gateway = respan_bridge.start(self.settings)
        self.feed.start()
        if not self.offline:
            self.models.start()
            self.world.start()
            self.autopilot.start_worker()
            self.forward.start()
        Thread(target=self._loop, name="paper-engine", daemon=True).start()

    def stop(self):
        self.shutdown_event.set()
        if not self.offline:
            self.forward.stop()
        self.paper_live.stop()
        if not self.offline:
            self.autopilot.stop_worker()
        if self.bridge is not None:
            self.bridge.stop()
            self.bridge = None
        if self.gateway is not None:
            self.gateway.stop()
            self.gateway = None
        self.research_cancel.set()
        if not self.offline:
            self.world.stop()
        self.feed.stop()
        if not self.offline:
            self.models.stop()
        heartbeat.clear(self.data_dir)
        with self.lock:
            if self.qualification:
                self.qualification.flush()
        if self.research_thread:
            self.research_thread.join(timeout=25)

    def _set_running(self, value):
        self.running = value
        self.revision += 1

    def _start_paper(self):
        """Start the single paper account; the flag mirrors it for old clients."""
        self.paper_live.start(lambda: list(self.frame.get("quotes") or ()))
        self._set_running(True)

    def _stop_paper(self):
        self.paper_live.stop()
        self._set_running(False)

    def _loop(self):
        while not self.shutdown_event.is_set():
            try:
                frame = self.feed.snapshot()
                with self.lock:
                    self.frame = frame
                    now = time.time()
                    self.last_loop_at = now
                    if now - self._heartbeat_at >= 10:
                        self._heartbeat_at = now
                        heartbeat.write(self.data_dir, {
                            "role": "service", "last_loop_at": now,
                            "port": getattr(self, "port", None),
                            "version": __version__, "demo": self.offline,
                            "paper_running": self.paper_live.running,
                        })
                    if not self.offline:
                        self.models.offer(frame["quotes"], now)
                    # The legacy arbitrage ledger is a read-only scanner now.
                    # The single paper account is PaperLive, started explicitly.
                    self.account.update(frame["quotes"], now, running=False)
                    if not self.offline:
                        self._update_qualification(frame["quotes"], now)
                    if len({quote.venue for quote in self.account.quotes.values()}) == len(self.account.fees):
                        self.last_complete_feed = time.monotonic()
                    self.error = None
                    if (self.ai["automatic"] and self.ai["status"] != "running"
                            and time.monotonic() >= self.next_ai):
                        self._automatic_ai()
                    if (self.optimizer["enabled"] and not self.autopilot.enabled
                            and not self.autopilot.swarm.running.is_set()
                            and time.monotonic() >= self.next_research_check
                            and frame.get("catalog") and self.research["status"] != "running"):
                        self.next_research_check = time.monotonic() + 600
                        if self.optimizer["last_sample"] != available_sample_day():
                            self._start_research("recent")
            except Exception:
                with self.lock:
                    if self.error is None:
                        LOG.exception("Fehler im Paper-Motor")
                    self.error = "Paper-Motor pausiert nach einem internen Fehler. Details im Startfenster."
                    self._set_running(False)
            self.shutdown_event.wait(0.5)

    def _update_qualification(self, quotes, now):
        if self.qualification is None or self.qualification_error:
            return
        try:
            self.qualification.update(quotes, now)
        except (ValueError, KeyError, sqlite3.Error):
            LOG.exception("Fehler in der Live-Paper-Prüfung")
            self.qualification_error = "Live-Paper-Prüfung nach einem lokalen Fehler angehalten."
            try:
                self.qualification.set_running(False, now)
            except sqlite3.Error:
                LOG.exception("Pausenstatus des Prüfkontos konnte nicht gespeichert werden")

    def _feed_alert(self):
        return bool(self.error) or time.monotonic() - self.last_complete_feed >= 15

    def _automatic_ai(self):
        now = time.monotonic()
        eligible = tuple((item["symbol"], item["buy"], item["sell"])
                         for item in self.account.opportunities if item["eligible"])
        signature = (self._feed_alert(), eligible, self.research.get("report", {}).get("timestamp"))
        if signature == self.last_ai_signal and now - self.last_ai_sample < 900:
            self.next_ai = now + self.ai_interval
            return
        self.last_ai_signal = signature
        self.last_ai_sample = now
        self._request_ai(True)

    def _request_ai(self, automatic):
        execution_role = "fast_decision"
        if automatic:
            label, provider = self.ai["provider"], self.provider
        else:
            label, provider = self.providers.role_config("analyst", assigned_only=True)
            execution_role = "analyst"
            if provider is None:
                label, provider = self.ai["provider"], self.provider
                execution_role = "manual_fallback"
        if provider is None:
            return
        history = self.research.get("report", {})
        candidates = self.account.opportunities
        eligible = [item for item in candidates if item["eligible"]][:3]
        if automatic and (not eligible or self._feed_alert() or not self.paper_live.running):
            self.ai.update(status="complete", action="HOLD", route=None, latency_ms=None,
                           execution_role="local_rules", execution_provider=None, execution_model=None,
                           message="Warte auf eine zulässige Paper-Route.", ts=time.time())
            self.next_ai = time.monotonic() + self.ai_interval
            return
        if automatic and not self._automatic_provider_allowed(provider):
            self.ai.update(status="waiting", action="HOLD", route=None, latency_ms=None,
                           execution_role="local_rules", message="Automatische Provider-Nutzung ist nicht freigegeben.")
            self.next_ai = time.monotonic() + max(self.ai_interval, 60)
            return
        context = dict(
            mode="PAPER_ONLY", active=self.paper_live.running, feeds=self.frame["venues"],
            routes=[dict(symbol=item["symbol"], buy=item["buy"], sell=item["sell"], eligible=True,
                         net_bps=round(item["net_bps"], 2)) for item in eligible],
            best_net_bps=round(max((item["net_bps"] for item in candidates), default=0), 2)
            if candidates else None,
            calibration=self.account.calibration_snapshot(),
            historical={key: history[key] for key in ("training_rows", "holdout_rows", "holdout_signals",
                                                       "holdout_positive_after_delay") if key in history},
            feed_alert=self._feed_alert(),
            error=self.error,
        )
        self.ai.update(status="running", message="KI wertet den aktuellen Marktstatus aus.",
                       execution_role=execution_role, execution_provider=label,
                       execution_model=provider.model)
        self.next_ai = time.monotonic() + self.ai_interval
        Thread(target=self._analyze, args=(context, automatic, provider),
               name="ai-advisor", daemon=True).start()

    def _automatic_provider_allowed(self, provider):
        return verified_free_inference(provider)

    @staticmethod
    def _has_route(rows, route):
        return any(row.get("eligible") and (row["symbol"], row["buy"], row["sell"]) == route
                   for row in rows)

    def _analyze(self, context, automatic, provider=None):
        started = time.monotonic()
        retry_after = 0
        provider = provider or self.provider
        try:
            action, message, *details = (select_paper_route(provider, context["routes"])
                                         if automatic else advice(provider, context))
            if action == "BUY_SELL" and not self._has_route(context["routes"], details[0]):
                action = "HOLD"
                message = "Für die Modell-Empfehlung lag keine zulässige Paper-Route vor."
        except ProviderError as exc:
            status, message, action = "error", str(exc), None
            retry_after = exc.retry_after or 0
        except Exception:
            LOG.exception("Fehler beim KI-Provider")
            status, message, action = "error", "Unerwarteter KI-Fehler.", None
        else:
            status = "complete"
        with self.lock:
            assigned_analyst = self.providers.role_config("analyst", assigned_only=True)[1] if not automatic else None
            if provider != (assigned_analyst or self.provider):
                return
            # Advice is display-only: the frozen arbitrage ledger never executes
            # and the research models have no order permission.
            self.ai.update(status=status, message=message, action=action, route=None,
                           latency_ms=round((time.monotonic() - started) * 1000), ts=time.time())
            if status == "error" and automatic:
                self.next_ai = max(self.next_ai, time.monotonic() + max(60, retry_after))

    def _report_summary(self, report):
        summary = {key: report[key] for key in REPORT_FIELDS if key in report}
        if "processed_updates" not in summary and report.get("cleanup"):
            summary["processed_updates"] = sum(archive.get("updates", 0)
                                               for day in report.get("coverage", ())
                                               for archive in day.get("venues", {}).values())
        venues = tuple(self.account.fees)
        route_ids = {f"{a.lower()}_to_{b.lower()}" for a in venues for b in venues if a != b}
        summary["paper_positive_after_delay"] = sum(
            item.get("holdout", {}).get("positive_after_delay", 0)
            for routes in report.get("results", {}).values()
            for route, item in routes.items() if route in route_ids
        )
        return summary

    def _research_progress(self, progress):
        with self.lock:
            self.research["progress"] = dict(progress)

    def _save_optimizer(self):
        target = self.data_dir / "optimizer.json"
        pending = target.with_suffix(".tmp")
        pending.write_text(json.dumps(self.optimizer), encoding="utf-8")
        pending.replace(target)

    def _start_research(self, scope):
        if self.research["status"] == "running":
            return
        self.research.update(status="running", message="Historische Börsendaten werden ausgewertet.",
                             progress={"phase": "discovering"}, scope=scope)
        catalog = [*self.frame.get("catalog", []), *({"venue": venue} for venue in VENUES)]
        self.research_cancel = Event()
        self.next_research_check = time.monotonic() + 600
        self.research_thread = Thread(target=self._run_research,
                                      args=(scope, catalog, available_sample_day(), self.research_cancel),
                                      name="research", daemon=True)
        self.research_thread.start()

    def _run_research(self, scope, catalog, sample_day, cancel):
        try:
            report = run_research(self.data_dir, sample_months=4 if scope == "recent" else None,
                                  progress=self._research_progress, catalog=catalog,
                                  fee_bps=self.scan_fees, cancel=cancel, full=scope == "all")
            with self.lock:
                if report.get("persisted"):
                    self.account.load_historical_buffers(report)
                    self.research["report"] = self._report_summary(report)
                    self.optimizer["last_sample"] = sample_day
                    if self.optimizer["enabled"]:
                        self._save_optimizer()
                else:
                    self.next_research_check = time.monotonic() + 6 * 3600
                self.research.update(status="complete", message=report["message"],
                                     cleanup=report.get("cleanup"))
                if self.optimizer["enabled"] and self.ai["status"] != "running":
                    self.next_ai = 0.0
        except Exception as exc:
            if not cancel.is_set():
                LOG.exception("Historische Auswertung fehlgeschlagen")
            with self.lock:
                self.research.update(status="idle" if cancel.is_set() else "error",
                                     message="Historische Auswertung unterbrochen.",
                                     cleanup=getattr(exc, "cleanup", None))
                self.next_research_check = time.monotonic() + 6 * 3600

    def _role_summary(self):
        snap = self.providers.snapshot()
        profiles = {item["id"]: item for item in snap.get("profiles", [])}
        roles = snap.get("roles", {})
        summary = {}
        for role in VALID_ROLES:
            pid = roles.get(role)
            info = profiles.get(pid) if pid else None
            cfg_label, cfg = self.providers.role_config(role, assigned_only=(role != "fast_decision"))
            if info is not None:
                summary[role] = {
                    "id": info["id"],
                    "label": info["label"],
                    "preset": info["preset"],
                    "model": info["model"],
                    "ready": cfg is not None,
                    "automation": automatic_inference_policy(cfg) if cfg is not None else None,
                }
            elif role == "fast_decision" and cfg is not None:
                summary[role] = {
                    "id": snap.get("active"),
                    "label": cfg_label,
                    "model": cfg.model,
                    "ready": True,
                    "fallback": True,
                }
            else:
                summary[role] = None
        return summary

    def _load_trainer_review(self):
        try:
            data = json.loads((self.data_dir / "models" / "trainer_review.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("verdict") not in ("KEEP_PAPER", "TUNE_FEATURES", "LOWER_RISK"):
            return None
        return data

    def _save_trainer_review(self, payload):
        models_dir = self.data_dir / "models"
        models_dir.mkdir(parents=True, exist_ok=True)
        target = models_dir / "trainer_review.json"
        pending = target.with_suffix(".tmp")
        pending.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(target)

    def _qualification_snapshot(self):
        qualification = {"error": self.qualification_error}
        if self.qualification is not None:
            try:
                qualification.update(self.qualification.snapshot())
            except sqlite3.Error:
                qualification["error"] = "Prüfkonto momentan nicht erreichbar."
        return qualification

    def _paper_account_snapshot(self, live=None):
        """Present the single PaperLive account in the shape gates expect.

        The legacy arbitrage ledger stays a market scanner.  Its audited
        balance is not mixed into the dashboard account.
        """
        live = live if live is not None else self.paper_live.snapshot()
        positions = live.get("positions") or []
        balances = []
        for venue in sorted({str(row.get("market", "")).split(":", 1)[0]
                             for row in positions if ":" in str(row.get("market", ""))}):
            assets = {row["symbol"]: row["quantity"] for row in positions
                      if str(row.get("market", "")).startswith(venue + ":")
                      and isinstance(row.get("symbol"), str)
                      and isinstance(row.get("quantity"), (int, float))}
            if assets:
                balances.append({"venue": venue, "assets": assets})
        return {
            "initial_eur": live.get("start_capital_eur"),
            "equity_eur": live.get("equity_eur"),
            "realized_eur": None,
            "pnl_eur": live.get("pnl_eur"),
            "cash_eur": live.get("cash_eur"),
            "trade_count": live.get("closed_total", 0),
            "max_drawdown_pct": live.get("drawdown_pct", 0.0),
            "max_drawdown_eur": None,
            "blocked_by_cost_count": 0,
            "seeded": bool(live.get("start_capital_eur")),
            "seed_symbol": None,
            "seed_venue": None,
            "history": live.get("history") or [],
            "trades": live.get("trades") or [],
            "positions": positions,
            "balances": balances,
            "cash_by_quote": live.get("cash_by_quote") or {},
            "paper_live": True,
        }

    def _allocation_snapshot(self, *, strategy_snap=None, qual_snap=None, account_snap=None):
        cfg = self.live_gate.config
        strategy = strategy_snap if strategy_snap is not None else self.models.snapshot()
        history = strategy.get("history") or {}
        report = history.get("report") if isinstance(history.get("report"), dict) else None
        qual = qual_snap if qual_snap is not None else self._qualification_snapshot()
        account = (account_snap if account_snap is not None
                   else self._paper_account_snapshot())
        kwargs = {
            "strategy_report": report,
            "qualification": qual,
            "max_coin_share": cfg.get("max_coin_share", 0.40),
            "reserve_share": cfg.get("reserve_share", 0.20),
            "current_balances": account.get("balances"),
        }
        if "champions" in inspect.signature(compute_allocation).parameters:
            kwargs["champions"] = self.autopilot.champions.summary()
        return compute_allocation(
            cfg.get("budget_eur", 25.0),
            self.frame.get("quotes", ()),
            self.frame.get("catalog", ()),
            **kwargs,
        )

    def _live_gate_snapshot(self, *, strategy_snap=None, qual_snap=None, account_snap=None):
        strategy = strategy_snap if strategy_snap is not None else self.models.snapshot()
        qual = qual_snap if qual_snap is not None else self._qualification_snapshot()
        account = (account_snap if account_snap is not None
                   else self._paper_account_snapshot())
        return self.live_gate.evaluate(strategy, qual, account)

    @staticmethod
    def _trainer_summary(strategy_snap, qual_snap, acc_snap, gate_snap):
        history = strategy_snap.get("history") or {}
        report = history.get("report") if isinstance(history.get("report"), dict) else {}
        ledger = history.get("ledger") if isinstance(history.get("ledger"), list) else []
        markets = []
        for market in (report.get("markets") or [])[:8]:
            if not isinstance(market, dict):
                continue
            fold = (market.get("folds") or [{}])[-1] or {}
            base = next((item for item in (fold.get("results") or ()) if item.get("case") == "base"), {})
            strat = base.get("strategy") or {}
            passive = base.get("passive") or {}
            markets.append({
                "symbol": market.get("symbol"),
                "qualified": bool(market.get("qualified")),
                "ending_eur": _finite_or_none(strat.get("ending_eur"), 2),
                "passive_eur": _finite_or_none(passive.get("ending_eur"), 2),
                "max_dd_pct": _finite_or_none(strat.get("max_drawdown_pct"), 2),
                "di_blocked": market.get("di_blocked_signals", 0),
            })
        deep = report.get("deep_models") or history.get("experimental") or {}
        deep_summary = {}
        for key in ("lstm", "ppo"):
            entry = deep.get(key)
            if isinstance(entry, dict) and isinstance(entry.get("base"), dict):
                deep_summary[key] = {
                    "ending_eur": _finite_or_none(entry["base"].get("ending_eur"), 2),
                    "max_dd_pct": _finite_or_none(entry["base"].get("max_drawdown_pct"), 2),
                }
        qual_stats = (qual_snap or {}).get("stats") or {}
        return {
            "mode": "PAPER_ONLY",
            "scope": report.get("scope"),
            "data_from": report.get("data_from"),
            "data_until": report.get("data_until"),
            "qualified": bool(report.get("qualified")),
            "venues": list(report.get("venues_covered") or ())[:8],
            "models": list(report.get("models_trained") or ())[:6],
            "markets": markets,
            "deep_models": deep_summary or None,
            "ledger_runs": len(ledger),
            "cleanup_verified": bool((report.get("cleanup") or {}).get("verified")),
            "paper": {
                "equity_eur": _finite_or_none((acc_snap or {}).get("equity_eur"), 2),
                "max_dd_pct": _finite_or_none((acc_snap or {}).get("max_drawdown_pct"), 2),
                "trades": (acc_snap or {}).get("trade_count", 0),
            },
            "qualification": {
                "closed_cycles": qual_stats.get("closed_cycles", 0),
                "closed_net_eur": _finite_or_none(qual_stats.get("closed_cycle_net_eur"), 4),
                "advantage_eur": _finite_or_none((qual_snap or {}).get("advantage_eur"), 4),
            },
            "live_ready": bool((gate_snap or {}).get("live_ready")),
        }

    def _trainer_review_configs(self, *, automatic=False):
        candidates = []
        label, config = self.providers.role_config("trainer", assigned_only=True)
        if config is not None:
            candidates.append((label, config))
        if automatic:
            candidates.append(self.providers.role_config("analyst", assigned_only=True))
            candidates.extend(self.providers.inference_configs(free_only=True))
        else:
            candidates.extend(self.providers.trainer_configs())
        configs = []
        seen = set()
        for cand_label, cand_cfg in candidates:
            if cand_cfg is None:
                continue
            if automatic and not self._automatic_provider_allowed(cand_cfg):
                continue
            key = (
                cand_cfg.base_url,
                cand_cfg.model,
                cand_cfg.protocol,
                cand_cfg.api_key,
                cand_cfg.api_key_env,
            )
            if key in seen:
                continue
            seen.add(key)
            configs.append((cand_label, cand_cfg))
        return configs

    def _on_training_complete(self, report=None, **_kwargs):
        with self.lock:
            if (self.autopilot.enabled
                    and self.autopilot.queue.get_meta("scope", "core") == "everything"):
                # The complete pipeline runs its own free-only advisory round.
                return
            configs = self._trainer_review_configs(automatic=True)
            if configs:
                self._start_trainer_review(configs)

    def _prepare_free_training_providers(self):
        self.models.news_wake.set()
        installed = self.providers.inference_configs(free_only=True)
        if not any(config.preset == "ollama" for _, config in installed) and local_ai.running(timeout=0.5):
            try:
                models = local_ai.models()
            except local_ai.LocalAIError:
                models = []
            model = next((name for name in ("spreadwerk-qwen:latest", local_ai.DEFAULT_MODEL, local_ai.FAST_MODEL, local_ai.TINY_MODEL)
                          if name in models), None)
            if model:
                self.providers.save({
                    "preset": "ollama", "label": "Ollama lokal", "model": model, "role": "none",
                })
        summary = self.providers.prepare(free_only=True)
        with self.lock:
            self._sync_provider()
        return summary

    def _record_pipeline_review(self, result):
        data = result.get("data") or {}
        review = {
            "status": "complete", "provider": result.get("provider"), "model": result.get("model"),
            "verdict": data.get("verdict"), "summary": data.get("summary"),
            "actions": [], "ts": time.time(),
        }
        with self.lock:
            try:
                self._save_trainer_review(review)
            except OSError:
                LOG.warning("Beratungsergebnis konnte nicht gespeichert werden.")
            self.ai["trainer_review"] = review
            self._snapshot_at = 0.0

    def _start_trainer_review(self, configs=None):
        with self.lock:
            if self.shutdown_event.is_set() or self._trainer_review_running:
                return False
            if configs is None:
                configs = self._trainer_review_configs(automatic=False)
            if not configs:
                return False
            strategy = self.models.snapshot()
            qual = self._qualification_snapshot()
            try:
                account = self._paper_account_snapshot()
            except sqlite3.Error:
                account = {}
            gate = self._live_gate_snapshot(strategy_snap=strategy, qual_snap=qual, account_snap=account)
            summary = self._trainer_summary(strategy, qual, account, gate)
            self._trainer_review_running = True
            first_label, first_cfg = configs[0]
            self.ai["trainer_review"] = {
                "status": "running",
                "verdict": None,
                "summary": "KI-Trainer wertet Trainings- und Risikodaten aus …",
                "actions": [],
                "provider": first_label,
                "model": first_cfg.model,
            }
            self._snapshot_at = 0.0
            Thread(
                target=self._run_trainer_review,
                args=(configs, summary),
                name="ai-trainer-coach",
                daemon=True,
            ).start()
            return True

    def _run_trainer_review(self, configs, summary):
        last_error = None
        last_label = configs[0][0]
        last_model = configs[0][1].model
        result_payload = None
        try:
            for label, config in configs:
                if self.shutdown_event.is_set():
                    break
                last_label = label
                last_model = config.model
                try:
                    review = training_review(config, summary)
                except ProviderError as exc:
                    last_error = str(exc)
                    continue
                except Exception:
                    LOG.exception("Fehler bei der KI-Trainer-Auswertung")
                    last_error = "Unerwarteter Fehler bei der KI-Trainer-Auswertung."
                    continue
                result_payload = {
                    "status": "complete",
                    "verdict": review["verdict"],
                    "summary": review["summary"],
                    "actions": review["actions"],
                    "provider": label,
                    "model": config.model,
                    "ts": time.time(),
                }
                try:
                    self._save_trainer_review(result_payload)
                except OSError:
                    LOG.warning("KI-Trainer-Auswertung konnte nicht gespeichert werden")
                break
            if result_payload is None and not self.shutdown_event.is_set():
                err_msg = last_error or "KI-Trainer-Auswertung fehlgeschlagen."
                result_payload = {
                    "status": "error",
                    "verdict": None,
                    "error": err_msg,
                    "summary": err_msg,
                    "actions": [],
                    "provider": last_label,
                    "model": last_model,
                    "ts": time.time(),
                }
        finally:
            with self.lock:
                self._trainer_review_running = False
                if result_payload is not None and not self.shutdown_event.is_set():
                    self.ai["trainer_review"] = result_payload
                self._snapshot_at = 0.0

    def _sync_provider(self):
        previous_roles = self.ai.get("roles")
        self.ai["roles"] = self._role_summary()
        self.ai["analyst_configured"] = self.providers.role_config("analyst", assigned_only=True)[1] is not None
        label, provider = self.providers.role_config("fast_decision")
        if provider is None:
            label, provider = self.providers.active_config()
        if provider is None:
            label, provider = self.configured_ai
        if provider == self.provider and self.ai["provider"] == label and previous_roles == self.ai["roles"]:
            return
        self.provider = provider
        self.revision += 1
        self.next_ai = 0.0
        self.last_ai_signal = None
        automatic = bool(provider) and (self.optimizer["enabled"] or self.ai["automatic"])
        self.ai.update(status="idle", configured=bool(provider), provider=label,
                       automatic=automatic, model=provider.model if provider else None,
                       message="Bereit zur Analyse" if provider else "Wähle einen Anbieter im Dashboard.",
                       action=None, route=None, latency_ms=None)

    def provider_command(self, path, data):
        try:
            if path == "/api/providers/models":
                return 200, self.providers.discover(data)
            if path == "/api/providers/prepare":
                if data:
                    return 400, {"message": "Ungültige Anbieteraktion."}
                summary = self.providers.prepare()
                with self.lock:
                    self._sync_provider()
                return 200, {"ok": True, **summary,
                             "roles": self.providers.snapshot()["roles"]}
            if path == "/api/providers/role":
                if not isinstance(data, dict) or not (set(data) <= {"role", "id"} and "role" in data):
                    return 400, {"message": "Ungültige Rollenzuordnung."}
                self.providers.set_role(data["role"], data.get("id"))
                with self.lock:
                    self._sync_provider()
                snap = self.providers.snapshot()
                return 200, {"roles": snap["roles"], "profiles": snap["profiles"]}
            if path == "/api/providers/save":
                result = self.providers.save(data)
            elif path == "/api/providers/remove" and set(data) == {"id"}:
                self.providers.remove(data["id"])
                result = None
            else:
                return 400, {"message": "Ungültige Anbieteraktion."}
            with self.lock:
                self._sync_provider()
            snap = self.providers.snapshot()
            return 200, {"profile": result, "roles": snap["roles"]}
        except (ProviderError, ValueError, KeyError) as exc:
            return 400, {"message": str(exc)}
        except OSError:
            return 503, {"message": "Anbieterprofil konnte nicht gespeichert werden."}

    def autopilot_command(self, path, data):
        try:
            if path == "/api/autopilot/cancel":
                if set(data) != {"job_id"} or not isinstance(data["job_id"], str):
                    return 400, {"message": "Ungültiger Job."}
                cancelled = self.autopilot.cancel(data["job_id"])
                return 202, {"ok": True, "cancelled": cancelled,
                             "autopilot": self.autopilot.snapshot()}
            if path != "/api/autopilot" or not isinstance(data, dict):
                return 400, {"message": "Ungültige Autopilot-Aktion."}
            action = data.get("action")
            if action == "start":
                scope = data.get("scope", "core")
                all_models = data.get("all_models", False)
                continuous = data.get("continuous", True)
                wait_for_quotes = data.get("wait_for_quotes", True)
                if (scope not in _AUTOPILOT_SCOPES or type(all_models) is not bool
                        or type(continuous) is not bool or type(wait_for_quotes) is not bool):
                    return 400, {"message": "Ungültige Trainingsparameter."}
                result = self.autopilot.enable(scope=scope, all_models=all_models,
                                               continuous=continuous,
                                               wait_for_quotes=wait_for_quotes)
            elif action == "stop":
                result = self.autopilot.disable()
            elif action == "pause":
                result = self.autopilot.pause()
            elif action == "resume":
                result = self.autopilot.resume()
            elif action == "cycle":
                cycle_id = self.autopilot.start_cycle(
                    scope=data.get("scope"), all_models=data.get("all_models"),
                    continuous=data.get("continuous"),
                )
                result = self.autopilot.snapshot()
                result["started_cycle"] = cycle_id
            else:
                return 400, {"message": "Unbekannte Autopilot-Aktion."}
            return 202, {"ok": True, "autopilot": result}
        except RuntimeError as exc:
            return 409, {"message": str(exc)}
        except (ValueError, TypeError) as exc:
            return 400, {"message": str(exc)}
        except (OSError, sqlite3.Error):
            LOG.exception("Autopilot-Aktion fehlgeschlagen")
            return 503, {"message": "Autopilot momentan nicht erreichbar."}

    def lifecycle_command(self, data):
        action = data.get("action") if isinstance(data, dict) else None
        try:
            if action == "scan":
                return 200, {"ok": True, "manifest": self.autopilot.lifecycle.scan()}
            if action == "cleanup":
                return 200, {"ok": True, "result": self.autopilot.lifecycle.cleanup(
                    staging_allowed=self.research.get("status") != "running")}
            if action == "backup":
                return 200, {"ok": True, "result": self.autopilot.lifecycle.backup()}
            if action == "restore_test" and isinstance(data.get("path"), str):
                return 200, {"ok": True, "result": self.autopilot.lifecycle.restore_test(data["path"])}
            return 400, {"message": "Ungültige Lifecycle-Aktion."}
        except (ValueError, OSError, sqlite3.Error) as exc:
            return 400, {"message": str(exc)}

    def router_command(self, data):
        try:
            if not isinstance(data, dict) or set(data) - {"task", "prompt", "schema"}:
                return 400, {"message": "Ungültige Router-Anfrage."}
            task = data.get("task")
            prompt = data.get("prompt")
            schema = data.get("schema") or {}
            if not isinstance(schema, dict) or not isinstance(prompt, str):
                return 400, {"message": "Ungültige Router-Anfrage."}
            result = self.autopilot.router.run(task, prompt, schema=schema)
            return 200, {"ok": True, "result": result}
        except (ValueError, TypeError) as exc:
            return 400, {"message": str(exc)}
        except Exception as exc:
            return 502, {"message": str(exc)[:500]}

    def swarm_command(self, data):
        try:
            action = data.get("action")
            if action == "start" and set(data) <= {"action", "candidate_budget", "symbols", "start", "end"}:
                run_id = self.autopilot.swarm.start(**{key: value for key, value in data.items() if key != "action"})
                self.autopilot.start_worker()
                return 202, {"ok": True, "run_id": run_id}
            if data == {"action": "cancel"}:
                return 202, {"ok": True, "cancelled": self.autopilot.swarm.cancel()}
            return 400, {"message": "Unbekannte Schwarm-Aktion."}
        except ValueError as exc:
            return 400, {"message": str(exc)}
        except RuntimeError as exc:
            return 409, {"message": str(exc)}
        except sqlite3.Error:
            LOG.exception("Schwarm-Auftrag fehlgeschlagen")
            return 503, {"message": "Schwarm-Labor momentan nicht erreichbar."}

    def microtrade_command(self, data):
        """Start, stop, kill or re-arm the autonomous micro policy.

        Start and stop own the whole paper loop. A policy that is stopped must
        not silently hand the same ledger back to the legacy ticket loop.
        """
        if not isinstance(data, dict) or set(data) - {"action", "confirm"}:
            return 400, {"message": "Ungültige Mikrohandel-Anfrage."}
        action = data.get("action")
        try:
            if action == "start":
                self.paper_live.start_microtrade(
                    lambda: list(self.frame.get("quotes") or ()))
                self._set_running(True)
                self.revision += 1
                return 202, {"ok": True, "microtrade": self.paper_live.microtrade.snapshot(),
                             "paper_live": self.paper_live.snapshot()}
            if action == "stop":
                self.paper_live.stop_microtrade()
                self._set_running(False)
                self.revision += 1
                return 202, {"ok": True, "microtrade": self.paper_live.microtrade.snapshot(),
                             "paper_live": self.paper_live.snapshot()}
            if action == "kill":
                self.paper_live.kill_microtrade()
                self.revision += 1
                return 202, {"ok": True, "microtrade": self.paper_live.microtrade.snapshot()}
            if action == "reset":
                self.paper_live.reset_microtrade(data.get("confirm"))
                self.revision += 1
                return 200, {"ok": True, "microtrade": self.paper_live.microtrade.snapshot()}
        except ValueError as exc:
            return 409, {"message": str(exc),
                         "microtrade": self.paper_live.microtrade.snapshot()}
        return 400, {"message": "Unbekannte Mikrohandel-Aktion."}

    def paper_live_command(self, data):
        """Start or stop the one-click paper loop (coordinator plus tickets)."""
        data = data if isinstance(data, dict) else {}
        action = data.get("action")
        if action not in {"start", "stop", "close-cash-like", "flatten"}:
            return 400, {"message": "Ungültige Aktion."}
        if action == "flatten" and data.get("confirm") != "GLATTSTELLEN":
            return 400, {"message": "Bestätigung GLATTSTELLEN erforderlich."}
        if set(data) - ({"action", "confirm"} if action == "flatten" else {"action"}):
            return 400, {"message": "Ungültige Aktion."}
        if action == "start":
            self._start_paper()
        elif action == "stop":
            self._stop_paper()
        elif action == "flatten":
            if self.paper_live.microtrade.active:
                return 409, {"message": "Mikrohandel zuerst stoppen, dann glattstellen."}
            result = self.paper_live.flatten_all()
            self.revision += 1
            return 200, {"paper_live": result["snapshot"],
                          "closed": len(result["closed"]), "skipped": result["skipped"]}
        else:
            result = self.paper_live.close_cash_like()
            self.revision += 1
            return 200, {"paper_live": result["snapshot"],
                          "closed": len(result["closed"]), "skipped": len(result["skipped"])}
        self.revision += 1
        return 202, {"paper_live": self.paper_live.snapshot()}

    def command(self, path, data):
        self._snapshot_at = 0.0
        try:
            return self._dispatch_command(path, data)
        finally:
            self._snapshot_at = 0.0

    def _dispatch_command(self, path, data):
        if path == "/api/global":
            if data != {"action": "refresh"}:
                return 400, {"message": "Ungültige Weltmarkt-Aktion."}
            self.world.request_refresh()
            return 202, {"ok": True, "message": "Weltmarkt-Aktualisierung läuft im Hintergrund.",
                         "world": self.world.snapshot()}
        if path.startswith("/api/providers/"):
            return self.provider_command(path, data)
        if path == "/api/paper-live":
            return self.paper_live_command(data)
        if path == "/api/microtrade":
            return self.microtrade_command(data)
        if path.startswith("/api/autopilot"):
            return self.autopilot_command(path, data)
        if path == "/api/lifecycle":
            return self.lifecycle_command(data)
        if path == "/api/router":
            return self.router_command(data)
        if path == "/api/swarm":
            return self.swarm_command(data)
        if path == "/api/pipeline":
            if data is not None and (not isinstance(data, dict) or set(data) - {"continuous"}
                                     or type(data.get("continuous", False)) is not bool):
                return 400, {"message": "Ungültige Aktion."}
            return self.autopilot_command("/api/autopilot", {
                "action": "start", "scope": "everything", "all_models": True,
                "continuous": (data or {}).get("continuous", False),
            })
        if path == "/api/strategy/cancel":
            if data != {}:
                return 400, {"message": "Ungültige Aktion."}
            self.models.cancel_history()
            self.autopilot.cancel_owned()
            return 202, {"ok": True}
        if path == "/api/strategy" and data.get("scope") == "full_history":
            if set(data) - {"scope", "all_models"}:
                return 400, {"message": "Ungültiger Trainingsauftrag."}
            return self.autopilot_command("/api/autopilot", {
                "action": "start", "scope": "full_history", "continuous": False,
                "all_models": data.get("all_models", True),
            })
        with self.lock:
            if (self.autopilot.swarm.running.is_set()
                    and (path in ("/api/research", "/api/strategy") or path == "/api/optimize" and "scope" in data)):
                return 409, {"message": "Ein Schwarm-Lauf belegt das Archiv- und Trainingsfenster."}
            if path == "/api/run" and data.keys() == {"running"} and type(data["running"]) is bool:
                if data["running"] and self.error:
                    return 409, {"message": self.error}
                if data["running"]:
                    self._start_paper()
                else:
                    self._stop_paper()
            elif path == "/api/qualification" and set(data) == {"running"} and type(data["running"]) is bool:
                if self.qualification_error or self.qualification is None:
                    return 409, {"message": self.qualification_error}
                try:
                    self.qualification.set_running(data["running"], time.time())
                except sqlite3.Error:
                    LOG.exception("Pausenstatus des Prüfkontos konnte nicht gespeichert werden")
                    return 503, {"message": "Prüfkonto momentan nicht erreichbar."}
            elif path == "/api/research" and not data:
                self._start_research("recent")
            elif path == "/api/strategy" and set(data) <= {"scope", "all_models"}:
                scope = data.get("scope", "all_markets")
                all_models = data.get("all_models", True)
                if scope not in _STRATEGY_SCOPES or type(all_models) is not bool:
                    return 400, {"message": "Ungültige Aktion."}
                self._start_strategy(scope, all_models)
            elif path == "/api/strategy/coach" and not data:
                configs = self._trainer_review_configs(automatic=False)
                if not configs:
                    return 409, {"message": "Kein KI-Trainer-Anbieter konfiguriert."}
                if self._trainer_review_running:
                    return 409, {"message": "KI-Trainer-Auswertung läuft bereits."}
                self._start_trainer_review(configs)
            elif path == "/api/strategy/qwen" and set(data or {}) <= {"role", "base_model", "probe", "blocking"}:
                role = (data or {}).get("role", "fast_decision")
                base_model = (data or {}).get("base_model", "")
                probe = bool((data or {}).get("probe", False))
                blocking = bool((data or {}).get("blocking", False))
                if role not in ("fast_decision", "analyst", "trainer", "both", "none") or not isinstance(base_model, str):
                    return 400, {"message": "Ungültige Qwen-Trainingsparameter."}
                request_qwen = getattr(self.models, "request_qwen_training", None)
                if request_qwen is None or not request_qwen(role=role, base_model=base_model, run_probe=probe, blocking=blocking):
                    return 409, {"message": "Offline-Qwen-Training läuft bereits."}
                self.providers._load()
                self._sync_provider()
                return 202, {"ok": True, "qwen": self.models.snapshot().get("qwen")}
            elif path == "/api/training/suite" and set(data or {}) <= {"action", "scope", "max_markets"}:
                action = str((data or {}).get("action") or "start")
                if action == "stop":
                    stopped = self.models.stop_suite()
                    return 202, {"ok": True, "stopped": stopped, "suite": self.models.suite_snapshot()}
                scope = str((data or {}).get("scope") or "all_markets")
                if scope not in ("core", "all_markets", "orderbook", "full_history"):
                    return 400, {"message": "Unbekannter Trainingsumfang."}
                try:
                    max_markets = int((data or {}).get("max_markets") or 30)
                except (TypeError, ValueError):
                    return 400, {"message": "Ungültige Marktbreite."}
                if not 1 <= max_markets <= 60:
                    return 400, {"message": "Marktbreite muss zwischen 1 und 60 liegen."}
                if not self.models.request_suite_training(scope=scope, max_markets=max_markets):
                    return 409, {"message": "Die Trainings-Suite läuft bereits oder der Dienst wird beendet."}
                return 202, {"ok": True, "suite": self.models.suite_snapshot()}
            elif path == "/api/allocation":
                try:
                    self.live_gate.update_config(data)
                    return 200, {
                        "allocation": self._allocation_snapshot(),
                        "live_gate": self._live_gate_snapshot(),
                    }
                except (ValueError, TypeError) as exc:
                    return 400, {"message": str(exc)}
                except (OSError, sqlite3.Error):
                    return 503, {"message": "Kapitalaufteilung momentan nicht erreichbar."}
            elif path == "/api/live-gate":
                armed = data.get("armed")
                raw_confirm = data.get("confirm")
                confirm = "" if raw_confirm is None else raw_confirm
                if type(armed) is not bool or not isinstance(confirm, str):
                    return 400, {"message": "Ungültige Schutzschleusen-Parameter."}
                try:
                    return self.live_gate.set_armed(
                        armed,
                        confirm,
                        self.models.snapshot(),
                        self._qualification_snapshot(),
                        self._paper_account_snapshot(),
                    )
                except (ValueError, TypeError) as exc:
                    return 400, {"message": str(exc)}
                except (OSError, sqlite3.Error):
                    return 503, {"message": "Schutzschleuse momentan nicht erreichbar."}
            elif (path == "/api/sentiment" and set(data) == {"text"}
                  and isinstance(data["text"], str) and 0 < len(data["text"].strip()) <= 1000):
                if not self.models.request_sentiment(data["text"].strip()):
                    return 409, {"message": "FinBERT wertet bereits eine Nachricht aus."}
            elif path == "/api/sentiment/news" and set(data) == {"paused"} and type(data["paused"]) is bool:
                self.models.set_news_paused(data["paused"])
            elif path == "/api/sentiment/refresh" and set(data or {}) <= {"include_providers"}:
                include_providers = bool((data or {}).get("include_providers", True))
                refresh_fn = getattr(self.models, "refresh_news_now", None)
                news_state = refresh_fn(include_providers=include_providers) if refresh_fn else {}
                return 200, {"ok": True, "news": news_state}
            elif path == "/api/sentiment/train" and set(data or {}) <= {"use_provider", "blocking"}:
                use_provider = bool((data or {}).get("use_provider", True))
                blocking = bool((data or {}).get("blocking", False))
                train_fn = getattr(self.models, "request_finbert_provider_training", None)
                if train_fn is None:
                    return 409, {"message": "FinBERT-Trainingsdienst nicht verfügbar."}
                res = train_fn(use_provider=use_provider, blocking=blocking)
                if not res.get("started"):
                    return 409, {"message": res.get("error") or "FinBERT-Training konnte nicht gestartet werden."}
                return 202, {"ok": True, **res}
            elif path == "/api/research/cancel" and not data:
                self.research_cancel.set()
            elif path == "/api/optimize" and (
                (set(data) == {"scope"} and data["scope"] in ("recent", "archive", "all"))
                or data == {"enabled": False}
            ):
                enabled = "scope" in data
                self.optimizer.update(enabled=enabled, scope=data.get("scope", self.optimizer["scope"]))
                self._save_optimizer()
                if enabled:
                    self.ai["automatic"] = self.provider is not None
                    self.next_ai = 0.0
                    self.last_ai_signal = None
                    self._start_research(self.optimizer["scope"])
            elif path == "/api/ai" and (
                (data.keys() == {"automatic"} and type(data["automatic"]) is bool)
                or (data.keys() == {"analyze"} and data["analyze"] is True)
            ):
                if self.provider is None and ("automatic" in data or not self.ai["analyst_configured"]):
                    return 409, {"message": self.ai["message"]}
                if "automatic" in data:
                    self.ai["automatic"] = data["automatic"]
                    self.revision += 1
                    self.next_ai = 0.0
                    self.last_ai_signal = None
                elif self.ai["status"] != "running":
                    self._request_ai(False)
            else:
                return 400, {"message": "Ungültige Aktion."}
            return 202, {"ok": True}

    def _start_strategy(self, scope, all_models):
        live_quotes = list(self.frame.get("quotes", []))
        request_fn = self.models.request_history
        try:
            params = inspect.signature(request_fn).parameters
        except (TypeError, ValueError):
            params = {}
        if any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values()):
            return request_fn(scope=scope, all_models=all_models, live_quotes=live_quotes)
        kwargs = {}
        if "scope" in params:
            kwargs["scope"] = scope
        if "all_models" in params:
            kwargs["all_models"] = all_models
        if "live_quotes" in params:
            kwargs["live_quotes"] = live_quotes
        if kwargs:
            return request_fn(**kwargs)
        return request_fn()

    def _safe_agent_metrics(self, snap, action_info=None):
        account = snap.get("account") or {}
        qual = snap.get("qualification") or {}
        qual_stats = qual.get("stats") or {}
        qual_acc = qual.get("account") or {}
        strategy = snap.get("strategy") or {}
        history = strategy.get("history") or {}
        report = history.get("report") if isinstance(history.get("report"), dict) else {}
        cleanup = history.get("cleanup") or report.get("cleanup") or {}
        live = strategy.get("live") or {}
        sentiment = strategy.get("sentiment") or {}
        research = snap.get("research") or {}
        res_report = research.get("report") if isinstance(research.get("report"), dict) else {}
        opps = snap.get("opportunities") or []
        best_opp = max(opps, key=lambda item: item.get("net_bps", float("-inf")), default=None)

        metrics = {
            "app": "spreadwerk",
            "mode": "PAPER_ONLY",
            "paper_running": bool(snap.get("paper_running", snap.get("running"))),
            "venues_live": sum(
                1 for status in (snap.get("venues") or {}).values()
                if isinstance(status, str) and status.startswith("Live")
            ),
            "quotes_count": len(snap.get("quotes") or ()),
            "account": {
                "initial_eur": _finite_or_none(account.get("initial_eur"), 2),
                "equity_eur": _finite_or_none(account.get("equity_eur"), 4),
                "realized_eur": _finite_or_none(account.get("realized_eur"), 4),
                "pnl_eur": _finite_or_none(account.get("pnl_eur"), 4),
                "cash_eur": _finite_or_none(account.get("cash_eur"), 4),
                "trade_count": account.get("trade_count", 0),
                "max_drawdown_eur": _finite_or_none(account.get("max_drawdown_eur", 0.0), 4),
                "max_drawdown_pct": _finite_or_none(account.get("max_drawdown_pct", 0.0), 4),
                "blocked_by_cost_count": account.get("blocked_by_cost_count", 0),
            },
            "best_opportunity": {
                "symbol": best_opp.get("symbol"),
                "buy": best_opp.get("buy"),
                "sell": best_opp.get("sell"),
                "net_bps": _finite_or_none(best_opp.get("net_bps"), 2),
                "eligible": bool(best_opp.get("eligible")),
                "reason": best_opp.get("reason"),
            } if isinstance(best_opp, dict) else None,
            "qualification": {
                "running": bool(qual.get("running")),
                "aligned": bool(qual.get("aligned")),
                "aligned_frames": qual_stats.get("aligned_frames", 0),
                "closed_cycles": qual_stats.get("closed_cycles", 0),
                "closed_cycle_net_eur": _finite_or_none(qual_stats.get("closed_cycle_net_eur", 0.0), 6),
                "cycle_hurdle_bps": qual.get("cycle_hurdle_bps"),
                "max_drawdown_eur": _finite_or_none(qual.get("max_drawdown_eur", 0.0), 4),
                "trade_count": qual_acc.get("trade_count", 0),
                "equity_eur": _finite_or_none(qual_acc.get("equity_eur"), 4),
                "advantage_eur": _finite_or_none(qual.get("advantage_eur"), 6),
            },
            "strategy": {
                "history_status": history.get("status", "idle"),
                "scope": report.get("scope") if isinstance(report.get("scope"), str) else None,
                "qualified": bool(report.get("qualified")) if report else False,
                "markets_count": len(report.get("markets") or ()) if report else 0,
                "venues_covered": [v for v in (report.get("venues_covered") or ()) if isinstance(v, str)][:12],
                "models_trained": [m for m in (report.get("models_trained") or ()) if isinstance(m, str)][:12],
                "cleanup": {
                    key: cleanup[key]
                    for key in ("created", "deleted", "recovered", "remaining", "verified", "artifact_gc_deleted")
                    if key in cleanup and (isinstance(cleanup[key], (int, bool)))
                } if isinstance(cleanup, dict) else None,
                "live_status": live.get("status", "idle"),
                "live_action": live.get("action"),
                "live_samples": live.get("samples"),
                "live_labeled": live.get("labeled"),
                "sentiment_status": sentiment.get("status", "idle"),
                "sentiment_label": sentiment.get("label"),
            },
            "research": {
                "status": research.get("status", "idle"),
                "holdout_ready": bool(res_report.get("holdout_ready")) if res_report else False,
                "training_rows": res_report.get("training_rows"),
                "holdout_rows": res_report.get("holdout_rows"),
                "holdout_signals": res_report.get("holdout_signals"),
            },
        }
        autopilot = snap.get("autopilot") or {}
        current = autopilot.get("current") or {}
        champion = autopilot.get("candidate") or {}
        metrics["autopilot"] = {
            "enabled": bool(autopilot.get("enabled")),
            "state": autopilot.get("state"),
            "current_job": current.get("kind"),
            "progress_pct": (autopilot.get("progress") or {}).get("percent"),
            "candidate": champion.get("symbol"),
            "candidate_score_eur": _finite_or_none(champion.get("score_eur"), 4),
        }
        metrics["swarm"] = openclaw_mcp.swarm_status(snap)
        if action_info is not None:
            metrics["action"] = action_info
        return metrics

    @staticmethod
    def _format_agent_reply(metrics):
        acc = metrics["account"]
        qual = metrics["qualification"]
        strat = metrics["strategy"]
        lines = []
        action = metrics.get("action")
        if action:
            if action.get("accepted"):
                lines.append(
                    f"Aktion '{action['command']}' im PAPER_ONLY-Modus bestätigt (HTTP {action['status']})."
                )
            else:
                reason = action.get("message") or "nicht ausgeführt"
                lines.append(
                    f"Aktion '{action['command']}' im PAPER_ONLY-Modus abgelehnt ({reason})."
                )
        eq_text = f"{acc['equity_eur']:.2f} EUR" if acc["equity_eur"] is not None else "offen"
        dd_eur = acc["max_drawdown_eur"] if acc["max_drawdown_eur"] is not None else 0.0
        dd_pct = acc["max_drawdown_pct"] if acc["max_drawdown_pct"] is not None else 0.0
        blocked = acc["blocked_by_cost_count"] if acc["blocked_by_cost_count"] is not None else 0
        hurdle = qual["cycle_hurdle_bps"] if qual["cycle_hurdle_bps"] is not None else "-"
        paper_state = "läuft" if metrics["paper_running"] else "pausiert"
        qual_state = "läuft" if qual["running"] else "pausiert"
        lines.append(
            f"Spreadwerk (PAPER_ONLY): Paper-Simulation {paper_state}, Kontowert {eq_text}, "
            f"{acc['trade_count']} Trades, Max-Drawdown {dd_eur:.2f} EUR "
            f"({dd_pct:.2f} %), kostenblockiert {blocked}."
        )
        lines.append(
            f"Qualifikation {qual_state} ({qual['closed_cycles']} Umläufe, "
            f"Zyklus-Hürde {hurdle} Bp.). "
            f"ML-Labor: {strat['history_status']} ({strat['markets_count']} Märkte), "
            f"Live-Schattenmodell: {strat['live_status']}."
        )
        lines.append("```json\n" + json.dumps(metrics, ensure_ascii=False, allow_nan=False) + "\n```")
        return "\n".join(lines)

    def agent_api_completion(self, protocol, body, trusted_header=True):
        if protocol not in ("openai", "anthropic"):
            return 400, {"error": {"message": "Unbekanntes API-Protokoll."}}
        if not isinstance(body, dict):
            return 400, {"error": {"message": "Ungültige Anfrage."}}
        if "system" in body and body["system"] is not None and not isinstance(body["system"], (str, list)):
            return 400, {"error": {"message": "Ungültiger system-Parameter."}}
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return 400, {"error": {"message": "messages muss eine nicht-leere Liste sein."}}

        user_text = ""
        for message in messages:
            if not isinstance(message, dict) or message.get("role") not in ("system", "developer", "user", "assistant"):
                return 400, {"error": {"message": "Ungültiges Nachrichtenformat."}}
            if message["role"] == "user":
                user_text = _extract_message_text(message.get("content"))
        if not user_text.strip():
            return 400, {"error": {"message": "Letzte Benutzernachricht fehlt oder ist leer."}}

        raw_model = body.get("model")
        model = (
            raw_model.strip()[:256]
            if isinstance(raw_model, str) and raw_model.strip()
            else "spreadwerk-operator"
        )

        action_info = None
        parsed = _parse_agent_command(user_text)
        if parsed is not None:
            cmd_name, cmd_path, cmd_payload = parsed
            if cmd_name in ("invalid", "unsupported"):
                action_info = {
                    "command": cmd_payload or cmd_name,
                    "accepted": False,
                    "mode": "PAPER_ONLY",
                    "message": "Befehl im PAPER_ONLY-Modus nicht unterstützt.",
                }
            else:
                if not trusted_header:
                    return 403, {
                        "error": {
                            "type": "permission_error",
                            "message": "Steuerbefehle erfordern einen vertrauenswürdigen lokalen Client.",
                        }
                    }
                cmd_status, cmd_result = self.command(cmd_path, cmd_payload)
                action_info = {
                    "command": cmd_name,
                    "accepted": cmd_status in (200, 202) and cmd_result.get("ok") is True,
                    "status": cmd_status,
                    "mode": "PAPER_ONLY",
                    **({"message": cmd_result["message"]} if isinstance(cmd_result.get("message"), str) else {}),
                }

        try:
            snap = self.snapshot()
        except sqlite3.Error:
            return 503, {"error": {"message": "Paper-Konto momentan nicht erreichbar."}}

        metrics = self._safe_agent_metrics(snap, action_info=action_info)
        reply_text = self._format_agent_reply(metrics)
        prompt_tokens = max(1, len(user_text) // 4)
        completion_tokens = max(1, len(reply_text) // 4)

        if protocol == "anthropic":
            return 200, {
                "id": f"msg_{uuid4().hex[:24]}",
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": [{"type": "text", "text": reply_text}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {
                    "input_tokens": prompt_tokens,
                    "output_tokens": completion_tokens,
                },
            }
        return 200, {
            "id": f"chatcmpl-{uuid4().hex[:24]}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": reply_text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }

    def snapshot(self):
        if (self._snapshot_cache is not None
                and self._snapshot_rev == self.revision
                and time.monotonic() - self._snapshot_at < 0.25):
            return self._snapshot_cache
        with self.lock:
            if (self._snapshot_cache is not None
                    and self._snapshot_rev == self.revision
                    and time.monotonic() - self._snapshot_at < 0.25):
                return self._snapshot_cache
            frame = {key: value for key, value in self.frame.items() if key != "catalog"}
            qualification = self._qualification_snapshot()
            live_snap = self.paper_live.snapshot()
            account_snap = self._paper_account_snapshot(live_snap)
            strategy_snap = self.models.snapshot()
            live_gate_snap = self._live_gate_snapshot(
                strategy_snap=strategy_snap,
                qual_snap=qualification,
                account_snap=account_snap,
            )
            allocation_snap = self._allocation_snapshot(
                strategy_snap=strategy_snap,
                qual_snap=qualification,
                account_snap=account_snap,
            )
            universe_frame = {**frame, "catalog": list(self.frame.get("catalog", ()))}
            result = dict(
                **frame, app="spreadwerk", mode="PAPER_ONLY",
                running=self.running, paper_running=self.paper_live.running,
                capabilities={"full_history": True, "ambient_news": True, "recurring_pipeline": True},
                account=account_snap, opportunities=self.account.opportunities[:30],
                observations=list(self.account.observations), optimizer=dict(self.optimizer),
                qualification=qualification,
                calibration=self.account.calibration_snapshot(),
                research=dict(self.research), ai=dict(self.ai), error=self.error,
                strategy=strategy_snap,
                allocation=allocation_snap,
                live_gate=live_gate_snap,
                autopilot=self.autopilot.snapshot(),
                swarm=self.autopilot.swarm.snapshot(),
                universe=self.autopilot.universe.snapshot(universe_frame),
                lifecycle=self.autopilot.lifecycle.snapshot(),
                champions=self.autopilot.champions.summary(),
                paper_live=live_snap,
                microtrade=live_snap.get("microtrade"),
                forward_test=self.forward.snapshot(),
                # The dashboard polls every second; full history stays on /api/global.
                world={key: value for key, value in self.world.snapshot().items() if key != "markets"},
                news=self.models.news_headlines(),
            )
            self._snapshot_cache = result
            self._snapshot_at = time.monotonic()
            self._snapshot_rev = self.revision
            return result

    def dashboard_snapshot(self):
        frame = self.snapshot()
        strategy = frame["strategy"]
        history = strategy["history"]
        report = history.get("report")
        basket = (report or {}).get("basket")
        if basket is None:
            path = self.data_dir / "basket_backtest.json"
            try:
                modified = path.stat().st_mtime_ns
                if self._basket_report[0] != modified:
                    self._basket_report = modified, json.loads(path.read_text(encoding="utf-8"))
                basket = self._basket_report[1]
            except (OSError, ValueError):
                pass
        ledger_keys = ("finished_at", "duration_s", "scope", "data_from", "data_until",
                       "realtime_quotes_count", "realtime_from", "realtime_until", "venues_covered",
                       "models_trained", "di_blocked_signals", "qualified", "cleanup")
        compact_ledger = [
            {**{key: entry[key] for key in ledger_keys if key in entry},
             "markets_count": entry.get("markets_count", len(entry.get("markets") or []))}
            for entry in history.get("ledger", ())
        ]
        previous, summary = self._dashboard_report
        if report is not None and report is not previous:
            markets = report.get("markets") or []

            def rank(market):
                folds = market.get("folds") or []
                results = (folds[-1].get("results") or []) if folds else []
                ending = (results[0].get("strategy") or {}).get("ending_eur") if results else None
                return bool(market.get("qualified")), ending if isinstance(ending, (int, float)) else float("-inf")

            summary = {key: report[key] for key in
                       ("ts", "scope", "qualified", "venues_covered", "cleanup", "deep_models", "orderbook")
                       if key in report}
            summary["markets_count"] = len(markets)
            summary["markets"] = []
            for market in sorted(markets, key=rank, reverse=True)[:16]:
                folds = market.get("folds") or []
                cases = []
                for case in (folds[-1].get("results") or []) if folds else []:
                    metrics = {}
                    for kind in ("strategy", "passive", "fixed_trend"):
                        detail = case.get(kind) or {}
                        metrics[kind] = {key: detail[key] for key in ("ending_eur", "drawdown_locked")
                                         if key in detail}
                    cases.append({"case": case.get("case"), **metrics})
                summary["markets"].append({
                    "symbol": market["symbol"], "qualified": market.get("qualified"),
                    "fold_count": len(folds), "folds": [{"results": cases}] if folds else [],
                })
            realtime = report.get("realtime_context") or {}
            summary["realtime_context"] = {row["symbol"]: realtime[row["symbol"]]
                                           for row in summary["markets"] if row.get("symbol") in realtime}
            self._dashboard_report = report, summary
        display_history = {**history, "report": summary if report is not None else None, "ledger": compact_ledger}
        return {**frame, "basket": basket, "strategy": {**strategy, "history": display_history}}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"
    application: Application


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def log_message(self, format, *args):
        pass

    def _reply(self, status, body, mime, *, cache="no-store"):
        encoding = self.headers.get("Accept-Encoding", "")
        accept_gzip = any(token.strip().partition(";")[0].strip().lower() == "gzip"
                          and not re.search(r"\bq=0(?:\.0+)?\s*$", token)
                          for token in encoding.split(","))
        compressed = len(body) > 16_384 and accept_gzip
        if compressed:
            body = gzip.compress(body, compresslevel=1)
        chunked = self.path == "/mcp" and self.request_version == "HTTP/1.1"
        if chunked:
            self.protocol_version = "HTTP/1.1"
            self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        if chunked:
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
        else:
            self.send_header("Content-Length", str(len(body)))
        if compressed:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                         "object-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'")
        self.end_headers()
        try:
            if chunked:
                if body:
                    self.wfile.write(f"{len(body):x}\r\n".encode("ascii") + body + b"\r\n")
                self.wfile.write(b"0\r\n\r\n")
            else:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def _json(self, status, data):
        self._reply(status, json.dumps(data, ensure_ascii=False, allow_nan=False,
                                      separators=(",", ":")).encode("utf-8"),
                    "application/json")

    def _own_host(self):
        return f"{HOST}:{self.server.server_port}"

    def _swarm_status(self):
        try:
            params = parse_qs(urlsplit(self.path).query, strict_parsing=True, max_num_fields=2)
            if set(params) - {"run", "market"} or any(len(values) != 1 for values in params.values()):
                raise ValueError
            run_id = params.get("run", [None])[0]
            market = params.get("market", [None])[0]
            if run_id and not re.fullmatch(r"[a-f0-9]{32}", run_id):
                raise ValueError
            if market and not re.fullmatch(r"[A-Za-z]+:[A-Z0-9]{1,30}EUR", market):
                raise ValueError
            swarm = self.server.application.autopilot.swarm
            if market:
                result = swarm.market_report(market, run_id=run_id)
            else:
                result = swarm.snapshot(run_id=run_id, details=True)
                if run_id and result["status"] == "IDLE":
                    result = None
            if result is None:
                self._json(404, {"message": "Bericht nicht gefunden."})
            else:
                self._json(200, result)
        except ValueError:
            self._json(400, {"message": "Ungültige Schwarm-Abfrage."})
        except sqlite3.Error:
            self._json(503, {"message": "Schwarm-Labor momentan nicht erreichbar."})

    def do_GET(self):
        if self.headers.get("Host") != self._own_host():
            self._json(403, {"message": "Nur lokaler Zugriff."})
        elif self.path == "/api/health":
            self._json(200, self.server.application.health())
        elif self.path in ("/api/state", "/api/dashboard"):
            try:
                app = self.server.application
                self._json(200, app.dashboard_snapshot() if self.path == "/api/dashboard" else app.snapshot())
            except sqlite3.Error:
                self._json(503, {"message": "Paper-Konto momentan nicht erreichbar."})
        elif self.path == "/api/training/suite":
            self._json(200, self.server.application.models.suite_snapshot())
        elif self.path == "/api/global":
            self._json(200, self.server.application.world.snapshot())
        elif self.path == "/api/news":
            self._json(200, self.server.application.models.news_headlines(limit=40))
        elif self.path == "/api/benchmark":
            try:
                payload = (self.server.application.data_dir / "models" / "benchmark.json").read_bytes()
            except OSError:
                self._json(404, {"message": "Noch kein Benchmark vorhanden."})
            else:
                self._reply(200, payload, "application/json")
        elif self.path == "/api/strategy/report":
            report = self.server.application.models.snapshot()["history"].get("report")
            if report is None:
                self._json(404, {"message": "Noch kein abgeschlossener Modellbericht vorhanden."})
            else:
                self._json(200, report)
        elif self.path == "/api/providers":
            snapshot = self.server.application.providers.snapshot()
            gateway = self.server.application.gateway
            snapshot["gateway"] = gateway.snapshot() if gateway is not None else {
                "running": False,
                "reason": respan_bridge.unavailable_reason(self.server.application.settings),
            }
            self._json(200, snapshot)
        elif self.path == "/v1/models":
            self._json(200, {"object": "list", "data": list(AGENT_MODELS)})
        elif self.path == "/mcp":
            self._json(405, {"message": "MCP nutzt POST auf diesem Endpunkt."})
        elif self.path == "/api/catalog":
            with self.server.application.lock:
                catalog = self.server.application.frame.get("catalog", [])
            self._json(200, catalog)
        elif self.path == "/api/research/report":
            try:
                report = (self.server.application.data_dir / "research_report.json").read_bytes()
            except OSError:
                self._json(404, {"message": "Noch kein abgeschlossener Bericht vorhanden."})
            else:
                self._reply(200, report, "application/json")
        elif self.path == "/api/autopilot":
            self._json(200, self.server.application.autopilot.snapshot())
        elif self.path == "/api/swarm" or self.path.startswith("/api/swarm?"):
            self._swarm_status()
        elif self.path == "/api/autopilot/report":
            report = self.server.application.autopilot.latest_report()
            if report is None:
                self._json(404, {"message": "Noch kein Autopilot-Bericht vorhanden."})
            else:
                self._json(200, report)
        elif self.path == "/api/universe":
            with self.server.application.lock:
                frame = dict(self.server.application.frame)
            self._json(200, self.server.application.autopilot.universe.snapshot(frame))
        elif self.path == "/api/universe/broad" or self.path.startswith("/api/universe/broad?"):
            query = parse_qs(urlsplit(self.path).query)
            payload = broad_universe.snapshot(self.server.application.data_dir)
            if "budget" in query:
                try:
                    payload = {**payload, "allocation": broad_universe.allocate(
                        payload, query["budget"][0],
                        max_markets=int(query.get("limit", ["50"])[0]),
                        paper_only=query.get("paper", ["0"])[0] == "1")}
                except (TypeError, ValueError) as exc:
                    return self._json(400, {"message": str(exc)})
            self._json(200, payload)
        elif self.path == "/api/champions":
            self._json(200, self.server.application.autopilot.champions.summary())
        elif self.path == "/api/lifecycle":
            self._json(200, self.server.application.autopilot.lifecycle.snapshot())
        elif self.path == "/api/router":
            self._json(200, self.server.application.autopilot.router.status())
        elif self.path in STATIC:
            name, mime = STATIC[self.path]
            try:
                data = (ROOT / "static" / name).read_bytes()
            except OSError:
                self._json(404, {"message": "Oberfläche fehlt."})
            else:
                self._reply(200, data, mime)
        else:
            self._json(404, {"message": "Seite nicht vorhanden."})

    def _drain_body(self, limit=262_144):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if 0 < length <= limit:
            try:
                self.rfile.read(length)
            except (OSError, ValueError, TimeoutError):
                pass
        elif length > limit:
            self.close_connection = True

    def do_POST(self):
        agent_api = self.path in ("/v1/chat/completions", "/v1/messages")
        mcp_api = self.path == "/mcp"
        if (self.headers.get("Host") != self._own_host()
                or self.headers.get("Origin") not in (None, f"http://{self._own_host()}")
                or (not agent_api and not mcp_api and self.headers.get("X-Bot-Request") != "1")
                or self.headers.get_content_type() != "application/json"):
            self._drain_body()
            self._json(403, {"message": "Nur Anfragen der lokalen Oberfläche sind erlaubt."})
            return
        max_length = 65_536 if agent_api or mcp_api or self.path == "/api/router" else 4096
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= max_length:
                self._drain_body()
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, TimeoutError):
            self._json(400, {"message": "Ungültiger JSON-Inhalt."})
            return
        if mcp_api:
            settings = self.server.application.settings.get("openclaw")
            settings = settings if isinstance(settings, dict) else {}
            response = openclaw_mcp.rpc(body, self.server.server_port, settings.get("mcp_paper_control", True) is True)
            if response is None:
                self._reply(202, b"", "application/json")
            else:
                self._json(200, response)
            return
        if agent_api:
            protocol = "anthropic" if self.path == "/v1/messages" else "openai"
            trusted = self.headers.get("Origin") is None or self.headers.get("X-Bot-Request") == "1"
            status, result = self.server.application.agent_api_completion(
                protocol, body, trusted_header=trusted,
            )
            self._json(status, result)
            return
        status, result = self.server.application.command(self.path, body)
        self._json(status, result)


@contextmanager
def single_workspace(path):
    with path.open("a+b") as lock_file:
        lock_file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("Spreadwerk läuft bereits mit diesem Datenordner.") from None
        yield


def main():
    parser = argparse.ArgumentParser(description="Spreadwerk – lokale EUR-Papier-Simulation")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--open", action="store_true", help="Dashboard im Browser öffnen")
    parser.add_argument("--paper", action="store_true", help="Papier-Simulation sofort aktivieren")
    parser.add_argument("--research", action="store_true", help="Historische Auswertung sofort starten")
    parser.add_argument("--microtrade", action="store_true",
                        help="Autonomen Mikrohandel sofort starten (PAPER_ONLY)")
    parser.add_argument("--demo", action="store_true",
                        help="Offline-Demo: leeres Papierkonto, keine Netzverbindung")
    parser.add_argument("--version", action="store_true", help="Version ausgeben")
    args = parser.parse_args()
    if args.version:
        print(f"{RELEASE_NAME} {__version__}")
        return
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    if args.demo:
        # A demo never writes into the live ledger and never opens a socket.
        args.data_dir = ROOT / "demo"
        args.paper = args.microtrade = args.research = False
    if (args.open and not (args.paper or args.research or args.config)
            and args.data_dir == ROOT / "data"
            and open_running_dashboard(f"http://{HOST}:{args.port}")):
        return
    try:
        settings = load_settings(args.config)
        if args.demo:
            settings.setdefault("paper", {})["capital_eur"] = 100.0
        args.data_dir.mkdir(parents=True, exist_ok=True)
        feed = DemoFeed() if args.demo else None
        with single_workspace(args.data_dir / "spreadwerk.lock"), Server((HOST, args.port), Handler) as server:
            app = server.application = Application(args.data_dir, settings, running=args.paper,
                                                   feed=feed, offline=args.demo)
            app.port = server.server_port
            url = f"http://{HOST}:{server.server_port}"
            print(f"Spreadwerk {__version__} läuft unter {url} · PAPER_ONLY", flush=True)
            app.start()
            if args.research:
                app.command("/api/research", {})
            if args.demo:
                # Show a funded account with zero trades and zero positions.
                app.paper_live.engine.fund(app.paper_live.engine.budget_eur)
                print("Demo-Modus: keine Netzverbindung, Konto startet leer.", flush=True)
            micro_settings = settings.get("microtrade")
            autostart = bool(isinstance(micro_settings, dict)
                             and micro_settings.get("autostart") is True)
            if not args.demo and (args.microtrade or autostart):
                result = app.command("/api/microtrade", {"action": "start"})
                status = result[0] if isinstance(result, tuple) else 202
                print(f"Mikrohandel {'aktiv' if status == 202 else 'nicht gestartet'} · PAPER_ONLY",
                      flush=True)
            if args.open:
                timer = Timer(0.3, webbrowser.open, args=(url,))
                timer.daemon = True
                timer.start()
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                app.stop()
    except (RuntimeError, OSError, ValueError, TypeError, AttributeError) as exc:
        parser.exit(1, f"Spreadwerk konnte nicht starten. {exc}\n")


if __name__ == "__main__":
    main()
