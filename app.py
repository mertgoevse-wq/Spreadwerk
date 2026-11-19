"""Spreadwerk's loopback dashboard and paper trading coordinator."""
import argparse
import gzip
import json
import logging
import os
import re
import sqlite3
import time
import tomllib
import webbrowser
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, RLock, Thread, Timer
from urllib.error import URLError
from urllib.request import urlopen

from arbitrage import WATCH_FEES_BPS, PaperArbitrage
from market import VENUES, MarketFeed
from model_advisor import advice
from model_services import ModelServices
from provider_registry import ProviderRegistry
from providers import ProviderConfig, ProviderError
from qualification import Qualification
from research import recover_research_staging, run_research

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
STATIC = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/workbench.js": ("workbench.js", "text/javascript"),
}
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
    return settings


def open_running_dashboard(url):
    try:
        with urlopen(url + "/api/state", timeout=0.5) as response:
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


class Application:
    def __init__(self, data_dir, settings, running=False):
        self.data_dir = data_dir
        self.models = ModelServices(data_dir)
        self.lock = RLock()
        self.shutdown_event = Event()
        self.feed = MarketFeed()
        self.frame = {"quotes": [], "venues": {}}
        self.scan_fees = dict(WATCH_FEES_BPS)
        self.running = running
        self.revision = 0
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
            slippage_bps=numeric(paper.get("slippage_bps", 5), 0, 500, "Slippage"),
            min_net_bps=numeric(paper.get("min_net_bps", 10), 1, 1000, "Nettopuffer"),
        )
        self.qualification_error = None
        try:
            self.qualification = Qualification(data_dir / "qualification-v1.db")
        except (ValueError, sqlite3.Error):
            LOG.exception("Paper-Prüfkonto konnte nicht geöffnet werden")
            self.qualification = None
            self.qualification_error = "Paper-Prüfkonto konnte nicht geöffnet werden."
        label, self.provider, self.ai_interval = ai_config(settings.get("ai", {}))
        self.configured_ai = label, self.provider
        self.providers = ProviderRegistry(data_dir)
        active_label, active_provider = self.providers.active_config()
        if active_provider:
            label, self.provider = active_label, active_provider
        self.next_ai = 0.0
        self.last_ai_signal = None
        self.last_ai_sample = 0.0
        self.ai = dict(status="idle", configured=self.provider is not None, provider=label,
                       model=self.provider.model if self.provider else None,
                       automatic=False, message="Bereit zur Analyse" if self.provider else
                       "Wähle einen Anbieter im Dashboard.")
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

    def start(self):
        self.feed.start()
        self.models.start()
        Thread(target=self._loop, name="paper-engine", daemon=True).start()

    def stop(self):
        self.shutdown_event.set()
        self.research_cancel.set()
        self.feed.stop()
        self.models.stop()
        with self.lock:
            if self.qualification:
                self.qualification.flush()
        if self.research_thread:
            self.research_thread.join(timeout=25)

    def _set_running(self, value):
        self.running = value
        self.revision += 1
        self.account.pending = None
        self.account.preference = None

    def _loop(self):
        while not self.shutdown_event.is_set():
            try:
                frame = self.feed.snapshot()
                with self.lock:
                    self.frame = frame
                    now = time.time()
                    self.models.offer(frame["quotes"], now)
                    self.account.update(frame["quotes"], now, running=self.running)
                    self._update_qualification(frame["quotes"], now)
                    if len({quote.venue for quote in self.account.quotes.values()}) == len(self.account.fees):
                        self.last_complete_feed = time.monotonic()
                    self.error = None
                    if (self.ai["automatic"] and self.ai["status"] != "running"
                            and time.monotonic() >= self.next_ai):
                        self._automatic_ai()
                    if (self.optimizer["enabled"] and time.monotonic() >= self.next_research_check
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
        if self.provider is None:
            return
        history = self.research.get("report", {})
        candidates = self.account.opportunities
        eligible = [item for item in candidates if item["eligible"]][:3]
        context = dict(
            mode="PAPER_ONLY", active=self.running, feeds=self.frame["venues"],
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
        self.ai.update(status="running", message="KI wertet den aktuellen Marktstatus aus.")
        self.next_ai = time.monotonic() + self.ai_interval
        Thread(target=self._analyze, args=(context, automatic, self.revision, self.provider),
               name="ai-advisor", daemon=True).start()

    @staticmethod
    def _has_route(rows, route):
        return any(row.get("eligible") and (row["symbol"], row["buy"], row["sell"]) == route
                   for row in rows)

    def _analyze(self, context, automatic, revision, provider=None):
        started = time.monotonic()
        route = None
        provider = provider or self.provider
        try:
            action, message, *details = advice(provider, context)
            if action == "BUY_SELL":
                route = details[0]
                if not self._has_route(context["routes"], route):
                    action, route = "HOLD", None
                    message = "Für die Modell-Empfehlung lag keine zulässige Paper-Route vor."
        except ProviderError as exc:
            status, message, action = "error", str(exc), None
        except Exception:
            LOG.exception("Fehler beim KI-Provider")
            status, message, action = "error", "Unerwarteter KI-Fehler.", None
        else:
            status = "complete"
        with self.lock:
            if provider is not self.provider:
                return
            can_control = automatic and self.ai["automatic"] and revision == self.revision
            if action == "PAUSE" and can_control:
                if self.running and context["feed_alert"] and self._feed_alert():
                    self._set_running(False)
                    message = f"Simulation pausiert. {message}"
                elif self.running:
                    message = "Beide Börsen liefern weiterhin Kurse. Die Simulation läuft weiter."
            if (route and can_control and self.running and self.account.pending is None
                    and time.monotonic() - started <= 4
                    and self._has_route(self.account.opportunities, route)):
                self.account.preference = route, time.time() + 2
            self.ai.update(status=status, message=message, action=action, route=route,
                           latency_ms=round((time.monotonic() - started) * 1000), ts=time.time())
            if status == "error" and automatic:
                self.next_ai = max(self.next_ai, time.monotonic() + 60)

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

    def _sync_provider(self):
        label, provider = self.providers.active_config()
        if provider is None:
            label, provider = self.configured_ai
        if provider == self.provider and self.ai["provider"] == label:
            return
        self.provider = provider
        self.revision += 1
        self.account.preference = None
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
            if path == "/api/providers/save":
                result = self.providers.save(data)
            elif path == "/api/providers/remove" and set(data) == {"id"}:
                self.providers.remove(data["id"])
                result = None
            else:
                return 400, {"message": "Ungültige Anbieteraktion."}
            with self.lock:
                self._sync_provider()
            return 200, {"profile": result}
        except (ProviderError, ValueError, KeyError) as exc:
            return 400, {"message": str(exc)}
        except OSError:
            return 503, {"message": "Anbieterprofil konnte nicht gespeichert werden."}

    def command(self, path, data):
        if path.startswith("/api/providers/"):
            return self.provider_command(path, data)
        with self.lock:
            if path == "/api/run" and data.keys() == {"running"} and type(data["running"]) is bool:
                if data["running"] and self.error:
                    return 409, {"message": self.error}
                self._set_running(data["running"])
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
            elif path == "/api/strategy" and not data:
                self.models.request_history()
            elif (path == "/api/sentiment" and set(data) == {"text"}
                  and isinstance(data["text"], str) and 0 < len(data["text"].strip()) <= 1000):
                if not self.models.request_sentiment(data["text"].strip()):
                    return 409, {"message": "FinBERT wertet bereits eine Nachricht aus."}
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
                    self._set_running(True)
                    self.ai["automatic"] = self.provider is not None
                    self.next_ai = 0.0
                    self.last_ai_signal = None
                    self._start_research(self.optimizer["scope"])
            elif path == "/api/ai" and (
                (data.keys() == {"automatic"} and type(data["automatic"]) is bool)
                or (data.keys() == {"analyze"} and data["analyze"] is True)
            ):
                if self.provider is None:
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

    def snapshot(self):
        with self.lock:
            frame = {key: value for key, value in self.frame.items() if key != "catalog"}
            qualification = {"error": self.qualification_error}
            if self.qualification is not None:
                try:
                    qualification.update(self.qualification.snapshot())
                except sqlite3.Error:
                    qualification["error"] = "Prüfkonto momentan nicht erreichbar."
            return dict(**frame, app="spreadwerk", mode="PAPER_ONLY", running=self.running,
                        account=self.account.snapshot(), opportunities=self.account.opportunities[:30],
                        observations=list(self.account.observations), optimizer=dict(self.optimizer),
                        qualification=qualification,
                        calibration=self.account.calibration_snapshot(),
                        research=dict(self.research), ai=dict(self.ai), error=self.error,
                        strategy=self.models.snapshot())


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    application: Application


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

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
        self.send_response(status)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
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
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def _json(self, status, data):
        self._reply(status, json.dumps(data, ensure_ascii=False, allow_nan=False,
                                      separators=(",", ":")).encode("utf-8"),
                    "application/json")

    def _own_host(self):
        return f"{HOST}:{self.server.server_port}"

    def do_GET(self):
        if self.headers.get("Host") != self._own_host():
            self._json(403, {"message": "Nur lokaler Zugriff."})
        elif self.path == "/api/state":
            try:
                self._json(200, self.server.application.snapshot())
            except sqlite3.Error:
                self._json(503, {"message": "Paper-Konto momentan nicht erreichbar."})
        elif self.path == "/api/providers":
            self._json(200, self.server.application.providers.snapshot())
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

    def do_POST(self):
        if (self.headers.get("Host") != self._own_host()
                or self.headers.get("Origin") not in (None, f"http://{self._own_host()}")
                or self.headers.get("X-Bot-Request") != "1"
                or self.headers.get_content_type() != "application/json"):
            self._json(403, {"message": "Nur Anfragen der lokalen Oberfläche sind erlaubt."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, TimeoutError):
            self._json(400, {"message": "Ungültiger JSON-Inhalt."})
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
    parser = argparse.ArgumentParser(description="Spreadwerk – lokale EUR-Arbitrage-Simulation")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--open", action="store_true", help="Dashboard im Browser öffnen")
    parser.add_argument("--paper", action="store_true", help="Paper-Simulation sofort aktivieren")
    parser.add_argument("--research", action="store_true", help="Historische Auswertung sofort starten")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    if (args.open and not (args.paper or args.research or args.config)
            and args.data_dir == ROOT / "data"
            and open_running_dashboard(f"http://{HOST}:{args.port}")):
        return
    try:
        settings = load_settings(args.config)
        args.data_dir.mkdir(parents=True, exist_ok=True)
        with single_workspace(args.data_dir / "spreadwerk.lock"), Server((HOST, args.port), Handler) as server:
            app = server.application = Application(args.data_dir, settings, running=args.paper)
            url = f"http://{HOST}:{server.server_port}"
            print(f"Spreadwerk läuft unter {url} · PAPER_ONLY", flush=True)
            app.start()
            if args.research:
                app.command("/api/research", {})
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
