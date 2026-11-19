"""Open Spreadwerk in a native Windows window and manage its loopback server."""
from __future__ import annotations

import argparse
import ctypes
import json
import logging
import sys
from contextlib import ExitStack, contextmanager
from ctypes.wintypes import RECT
from http.client import HTTPConnection, HTTPException
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Event, Thread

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

PORT = 8765
DATA_DIR = ROOT / "data"
LOG = logging.getLogger("spreadwerk.desktop")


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
        yield f"http://{HOST}:{port}/"
        return

    with ExitStack() as stack:
        try:
            data_dir.mkdir(parents=True, exist_ok=True)
            stack.enter_context(single_workspace(data_dir / "spreadwerk.lock"))
            server = stack.enter_context(Server((HOST, port), Handler))
        except (OSError, RuntimeError):
            if reuse and is_running_spreadwerk(port):
                yield f"http://{HOST}:{port}/"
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
        yield f"http://{HOST}:{server.server_port}/"


def initial_window_size() -> tuple[int, int]:
    work_area = RECT()
    if not ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(work_area), 0):
        return 1280, 850
    width = work_area.right - work_area.left
    height = work_area.bottom - work_area.top
    return max(400, min(1280, width - 48)), max(460, min(850, height - 48))


def show_window(webview, url: str, profile: Path) -> None:
    webview.settings["ALLOW_DOWNLOADS"] = True
    width, height = initial_window_size()
    window = webview.create_window(
        "Spreadwerk", url, width=width, height=height, min_size=(400, 460),
        background_color="#0d151d",
    )
    window.events.initialized += lambda renderer: renderer == "edgechromium"
    ready = Event()
    load_failed = Event()
    window.events.loaded += ready.set
    window.events.closed += ready.set

    def check_loaded():
        if window.events.shown.wait(10) and not ready.wait(12):
            load_failed.set()
            window.destroy()

    webview.start(check_loaded, gui="edgechromium", private_mode=False, storage_path=str(profile))
    if webview.renderer != "edgechromium" or not window.events.shown.is_set():
        raise RuntimeError("Microsoft Edge WebView2 Runtime fehlt oder ist nicht verfügbar.")
    if load_failed.is_set():
        raise RuntimeError("Microsoft Edge WebView2 hat die Oberfläche nicht geladen.")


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

        with dashboard(args.port, data_dir, args.config, args.paper, args.research) as url:
            show_window(webview, url, data_dir / "desktop-profile")
    except Exception as error:
        LOG.exception("Desktop-Start fehlgeschlagen")
        ctypes.windll.user32.MessageBoxW(
            None, f"Spreadwerk konnte nicht geöffnet werden.\n\n{error}", "Spreadwerk", 0x10,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
