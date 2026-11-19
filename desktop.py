"""Open Spreadwerk in a native Windows window and manage its loopback server."""
from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import sys
import time
import webbrowser
from contextlib import ExitStack, contextmanager
from ctypes.wintypes import RECT
from http.client import HTTPConnection, HTTPException
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

from app import (
    HOST,
    ROOT,
    Application,
    Handler,
    Server,
    load_settings,
    single_workspace,
)
from app import main as browser_main

PORT = 8766
DATA_DIR = ROOT / "data"
LOAD_TIMEOUT = 30
BROWSER_IDLE_MINUTES = 45
LOG = logging.getLogger("spreadwerk.desktop")


class WindowHandler(Handler):
    """Dashboard handler that remembers activity for the browser fallback."""

    def handle_one_request(self):
        self.server.last_request = time.monotonic()
        super().handle_one_request()


def is_running_spreadwerk(port: int) -> bool:
    connection = HTTPConnection(HOST, port, timeout=0.75)
    try:
        connection.request("GET", "/api/state")
        response = connection.getresponse()
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            return False
        state = json.loads(response.read(4 * 1024 * 1024))
        return isinstance(state, dict) and state.get("app") == "spreadwerk" and state.get("mode") == "PAPER_ONLY"
    except (HTTPException, OSError, ValueError):
        return False
    finally:
        connection.close()


@contextmanager
def dashboard(port: int, data_dir: Path, config: Path | None, paper: bool, research: bool):
    reuse = port == PORT and data_dir == DATA_DIR and config is None and not (paper or research)
    if reuse and is_running_spreadwerk(port):
        yield SimpleNamespace(url=f"http://{HOST}:{port}/", reused=True, server=None)
        return

    with ExitStack() as stack:
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            stack.enter_context(single_workspace(data_dir / "spreadwerk.lock"))
            server = stack.enter_context(Server((HOST, port), WindowHandler))
        except (OSError, RuntimeError):
            if reuse and is_running_spreadwerk(port):
                yield SimpleNamespace(url=f"http://{HOST}:{port}/", reused=True, server=None)
                return
            raise

        settings = load_settings(config)
        application = server.application = Application(data_dir, settings, running=paper)
        stack.callback(application.stop)
        application.start()
        if research:
            application.command("/api/research", {})

        worker = Thread(target=server.serve_forever, name="desktop-http", daemon=True)
        worker.start()
        stack.callback(worker.join)
        stack.callback(server.shutdown)
        yield SimpleNamespace(url=f"http://{HOST}:{server.server_port}/", reused=False, server=server)


@contextmanager
def window_profile(data_dir: Path):
    """Use the shared WebView2 profile, or a private one if another window owns it."""
    shared = data_dir / "desktop-profile"
    shared.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        try:
            stack.enter_context(single_workspace(shared / ".window.lock"))
        except RuntimeError:
            LOG.warning("WebView-Profil ist belegt; nutze ein eigenes Profil für diesen Start.")
            yield data_dir / f"desktop-profile-{os.getpid()}"
            return
        yield shared


def initial_window_size() -> tuple[int, int]:
    work_area = RECT()
    if not ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(work_area), 0):
        return 1280, 850
    width = work_area.right - work_area.left
    height = work_area.bottom - work_area.top
    return max(400, min(1280, width - 48)), max(460, min(850, height - 48))


def show_window(webview, url: str, profile: Path) -> bool:
    """Show the dashboard window; return False so the caller can fall back to the browser."""
    try:
        webview.settings["ALLOW_DOWNLOADS"] = True
        width, height = initial_window_size()
        window = webview.create_window(
            "Spreadwerk", url, width=width, height=height, min_size=(400, 460),
            background_color="#0d151d",
        )
        ready = Event()
        window.events.loaded += ready.set
        window.events.closed += ready.set

        def apply_window_icon():
            try:
                hwnd = 0
                for _ in range(40):
                    hwnd = ctypes.windll.user32.FindWindowW(None, "Spreadwerk")
                    if hwnd:
                        break
                    time.sleep(0.1)
                if not hwnd:
                    return
                path = str(ROOT / "static" / "icon.ico")
                for size, which in ((32, 0), (16, 1)):
                    handle = ctypes.windll.user32.LoadImageW(
                        None, path, 1, size, size, 0x10,
                    )
                    if handle:
                        ctypes.windll.user32.SendMessageW(hwnd, 0x80, which, handle)
            except Exception:
                LOG.debug("Fenster-Icon konnte nicht gesetzt werden", exc_info=True)

        def check_loaded():
            shown = window.events.shown.wait(LOAD_TIMEOUT)
            if shown:
                apply_window_icon()
            if shown and not ready.wait(LOAD_TIMEOUT):
                LOG.warning("WebView2 hat die Oberfläche nicht innerhalb von %ss geladen.", LOAD_TIMEOUT)
                window.destroy()

        webview.start(check_loaded, gui="edgechromium", private_mode=False, storage_path=str(profile))
    except Exception:
        LOG.exception("WebView2 konnte das Fenster nicht öffnen")
        return False
    return webview.renderer == "edgechromium" and ready.is_set()


def keep_browser_session(server) -> None:
    """Serve the dashboard in the browser until it has been idle for a while."""
    idle_limit = BROWSER_IDLE_MINUTES * 60
    while True:
        time.sleep(30)
        last = getattr(server, "last_request", None)
        if last is None or time.monotonic() - last > idle_limit:
            LOG.warning("Browser-Fallback nach %s Minuten ohne Zugriff beendet.", BROWSER_IDLE_MINUTES)
            server.shutdown()
            return


def main() -> int:
    if "--browser" in sys.argv or "--open" in sys.argv:
        sys.argv = [arg for arg in sys.argv if arg not in {"--browser", "--open"}]
        sys.argv.append("--open")
        browser_main()
        return 0

    parser = argparse.ArgumentParser(description="Spreadwerk für Windows", epilog="--browser öffnet den Browser.")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--paper", action="store_true", help="Papierhandel beim Start aktivieren")
    parser.add_argument("--research", action="store_true", help="Historische Auswertung beim Start ausführen")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("Der Port muss zwischen 0 und 65535 liegen.")

    if sys.platform != "win32":
        parser.error("Die Desktop-App ist für Windows. Für den Browser: python app.py --open")

    try:
        data_dir = args.data_dir.resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        log_file = data_dir / "desktop.log"
        logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                            handlers=[RotatingFileHandler(log_file, encoding="utf-8", maxBytes=262144,
                                                          backupCount=1)])
        import webview

        with ExitStack() as runtime:
            instance = runtime.enter_context(dashboard(args.port, data_dir, args.config, args.paper, args.research))
            if instance.reused:
                # A running instance already owns the WebView2 profile; a second window would fail.
                LOG.warning("Spreadwerk läuft bereits; öffne das Dashboard im Browser.")
                webbrowser.open(instance.url)
                return 0
            profile = runtime.enter_context(window_profile(data_dir))
            if show_window(webview, instance.url, profile):
                return 0
            LOG.warning("WebView2 nicht verfügbar; öffne Spreadwerk im Browser unter %s", instance.url)
            webbrowser.open(instance.url)
            keep_browser_session(instance.server)
    except Exception as error:
        LOG.exception("Desktop-Start fehlgeschlagen")
        ctypes.windll.user32.MessageBoxW(
            None, f"Spreadwerk konnte nicht geöffnet werden.\n\n{error}", "Spreadwerk", 0x10,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
