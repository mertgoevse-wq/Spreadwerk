"""Operations for the 24/7 paper service: probe, watchdog, autostart.

The service is a local Python process on ``127.0.0.1:8766``.  This module
answers four questions without guessing:

* Is it running, and which version answers?  (``health``)
* When did it last tick?  (heartbeat written by ``app.py``)
* Who restarts it after a crash?  (``watch``)
* Does it start after a login?  (``install_autostart``)

Everything is local.  No key, no order path, no network outside loopback.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from collections import deque
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import heartbeat
from version import __version__

HOST = "127.0.0.1"
PORT = 8766
ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
PROBE_TIMEOUT = 2.0
WATCH_INTERVAL = 15.0
RESTART_WINDOW_SECONDS = 3600.0
MAX_RESTARTS_PER_HOUR = 20
STOP_FLAG = "stop.flag"
AUTOSTART_MARKER = "Spreadwerk watchdog autostart"
AUTOSTART_MANIFEST = "autostart.json"
LOG = logging.getLogger("spreadwerk.ops")


def _iso(moment=None) -> str:
    return (moment or datetime.now(UTC)).isoformat(timespec="seconds")


def _from_epoch(value):
    if not isinstance(value, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(float(value), UTC).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return None


def health(port: int = PORT, *, timeout: float = PROBE_TIMEOUT) -> dict | None:
    """Return the health payload, or ``None`` when nothing answers correctly."""
    try:
        with urlopen(f"http://{HOST}:{port}/api/health", timeout=timeout) as response:
            payload = json.loads(response.read(65_536))
    except (URLError, OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("app") != "spreadwerk":
        return None
    return payload


def python_executable(root: Path = ROOT) -> Path:
    """Prefer the project venv; fall back to the interpreter that runs us."""
    for candidate in (root / ".venv" / "Scripts" / "python.exe",
                      root / ".venv" / "bin" / "python"):
        if candidate.exists():
            return candidate
    return Path(sys.executable)


def service_command(*, root: Path = ROOT, data_dir: Path = DATA_DIR, port: int = PORT,
                    microtrade: bool = True, demo: bool = False) -> list[str]:
    command = [str(python_executable(root)), str(root / "app.py"),
               "--port", str(port), "--data-dir", str(data_dir)]
    if microtrade and not demo:
        command.append("--microtrade")
    if demo:
        command.append("--demo")
    return command


def start_service(*, root: Path = ROOT, data_dir: Path = DATA_DIR, port: int = PORT,
                  microtrade: bool = True, log_path: Path | None = None) -> subprocess.Popen:
    """Start the service detached from this process (no console window)."""
    log_path = log_path or (heartbeat.ops_dir(data_dir) / "service.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    # The child inherits the descriptor; the parent must not keep it open, or
    # every restart leaks one handle on the log file.
    with open(log_path, "ab", buffering=0) as handle:
        return subprocess.Popen(
            service_command(root=root, data_dir=data_dir, port=port, microtrade=microtrade),
            cwd=str(root), stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
            creationflags=flags, close_fds=True,
        )


def stop_service(data_dir: Path = DATA_DIR, *, port: int = PORT, timeout: float = 10.0) -> dict:
    """Ask the service to stop.  Paper only: no order is touched."""
    stopped = False
    payload = heartbeat.read(data_dir)
    pid = payload.get("pid") if payload else None
    if isinstance(pid, int) and pid > 0 and pid != os.getpid():
        try:
            os.kill(pid, 15)
            stopped = True
        except OSError:
            stopped = False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if health(port) is None:
            break
        time.sleep(0.25)
    return {"stopped": stopped or health(port) is None, "pid": pid,
            "running": health(port) is not None}


def clear_stale_lock(data_dir: Path = DATA_DIR) -> bool:
    """Remove ``spreadwerk.lock`` when no process holds it any more.

    The operating system releases the advisory lock when the owner dies, but
    the empty file stays behind.  We only delete a file we can lock ourselves,
    so a running service is never disturbed.
    """
    path = Path(data_dir) / "spreadwerk.lock"
    if not path.exists():
        return False
    try:
        with path.open("a+b") as handle:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return False
            try:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_UN)
            except OSError:
                return False
    except OSError:
        return False
    try:
        path.unlink()
    except OSError:
        return False
    LOG.info("Verwaiste Sperrdatei entfernt: %s", path)
    return True


# ----------------------------------------------------------------- autostart
def startup_folder() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise RuntimeError("APPDATA ist nicht gesetzt; Autostart braucht ein Windows-Profil.")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def autostart_path(folder: Path | None = None) -> Path:
    return (folder or startup_folder()) / "Spreadwerk Dienst.cmd"


def _autostart_script(root: Path = ROOT, data_dir: Path = DATA_DIR) -> str:
    python = python_executable(root)
    pythonw = python.with_name("pythonw.exe")
    interpreter = pythonw if pythonw.exists() else python
    return "\r\n".join([
        "@echo off",
        f"rem {AUTOSTART_MARKER}. Entfernen mit: tools\\ops.py --remove-autostart",
        f'cd /d "{root}"',
        f'start "" "{interpreter}" "{root / "tools" / "watchdog.py"}" --loop '
        f'--data-dir "{data_dir}"',
        "",
    ])


def install_autostart(*, root: Path = ROOT, data_dir: Path = DATA_DIR,
                      folder: Path | None = None) -> dict:
    """Create the login entry once; return a manifest with its hash."""
    target = autostart_path(folder)
    content = _autostart_script(root, data_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    changed = True
    if target.exists():
        try:
            with target.open("r", encoding="utf-8", errors="replace", newline="") as handle:
                changed = handle.read() != content
        except OSError:
            changed = True
    if changed:
        # Keep CRLF exactly once; the default text mode would double the CR.
        with target.open("w", encoding="utf-8", newline="") as handle:
            handle.write(content)
    manifest = {
        "installed": True,
        "path": str(target),
        "created_at": _iso(),
        "hash": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "interpreter": str(python_executable(root)),
        "root": str(root),
        "data_dir": str(data_dir),
        "changed": changed,
    }
    manifest_path = heartbeat.ops_dir(data_dir) / AUTOSTART_MANIFEST
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def remove_autostart(*, data_dir: Path = DATA_DIR, folder: Path | None = None) -> dict:
    target = autostart_path(folder)
    removed = False
    if target.exists():
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        if AUTOSTART_MARKER in text:
            try:
                target.unlink()
                removed = True
            except OSError:
                removed = False
    manifest = heartbeat.ops_dir(data_dir) / AUTOSTART_MANIFEST
    try:
        manifest.unlink(missing_ok=True)
    except OSError:
        pass
    return {"removed": removed, "path": str(target)}


def autostart_info(*, data_dir: Path = DATA_DIR, folder: Path | None = None) -> dict:
    target = autostart_path(folder)
    payload = {"path": str(target), "installed": False, "hash": None}
    if target.exists():
        try:
            with target.open("r", encoding="utf-8", errors="replace", newline="") as handle:
                text = handle.read()
        except OSError:
            text = ""
        payload["installed"] = AUTOSTART_MARKER in text
        if payload["installed"]:
            payload["hash"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    manifest = heartbeat.ops_dir(data_dir) / AUTOSTART_MANIFEST
    try:
        payload["manifest"] = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        payload["manifest"] = None
    return payload


# ------------------------------------------------------------------ watchdog
def _watchdog_log(data_dir: Path) -> logging.Logger:
    logger = logging.getLogger("spreadwerk.watchdog")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    log_path = heartbeat.ops_dir(data_dir) / "watchdog.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_path, encoding="utf-8", maxBytes=524_288, backupCount=2)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.propagate = False
    return logger


def watch(*, root: Path = ROOT, data_dir: Path = DATA_DIR, port: int = PORT,
          interval: float = WATCH_INTERVAL, max_restarts: int = MAX_RESTARTS_PER_HOUR) -> int:
    """Supervise the service until ``data/ops/stop.flag`` appears."""
    logger = _watchdog_log(data_dir)
    lock_path = heartbeat.ops_dir(data_dir) / "watchdog.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock_file:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            logger.info("Watchdog läuft bereits; zweiter Start beendet sich.")
            return 0
        return _watch_loop(logger, root=root, data_dir=data_dir, port=port,
                           interval=interval, max_restarts=max_restarts)


def _watch_loop(logger, *, root: Path, data_dir: Path, port: int,
                interval: float, max_restarts: int) -> int:
    stop_flag = heartbeat.ops_dir(data_dir) / STOP_FLAG
    try:
        stop_flag.unlink(missing_ok=True)
    except OSError:
        pass
    restarts: deque[float] = deque()
    process = None
    backoff = 2.0
    logger.info("Watchdog gestartet · Port %s · Datenordner %s", port, data_dir)
    try:
        while not stop_flag.exists():
            now = time.monotonic()
            alive = process is not None and process.poll() is None
            payload = health(port)
            age = heartbeat.age(data_dir)
            frozen = payload is not None and age is not None and age > heartbeat.STALE_SECONDS
            if not alive or payload is None or frozen:
                if alive and frozen:
                    logger.warning("Dienst antwortet, aber Herzschlag ist %.0f s alt; Neustart.", age)
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                    process = None
                elif alive and payload is None:
                    logger.warning("Dienst-Prozess läuft, aber /api/health antwortet nicht.")
                while restarts and now - restarts[0] > RESTART_WINDOW_SECONDS:
                    restarts.popleft()
                if len(restarts) >= max_restarts:
                    logger.error("Mehr als %s Neustarts pro Stunde; warte 5 Minuten.", max_restarts)
                    time.sleep(300)
                    restarts.clear()
                    continue
                clear_stale_lock(data_dir)
                try:
                    process = start_service(root=root, data_dir=data_dir, port=port)
                    restarts.append(time.monotonic())
                    logger.info("Dienst gestartet · PID %s · Versuch %s", process.pid, len(restarts))
                    backoff = 2.0
                except OSError:
                    logger.exception("Dienst konnte nicht gestartet werden.")
                    time.sleep(backoff)
                    backoff = min(60.0, backoff * 2)
                    continue
            heartbeat.write(data_dir, {"role": "watchdog", "port": port,
                                       "service_pid": process.pid if process else None,
                                       "healthy": payload is not None,
                                       "restarts_last_hour": len(restarts)},
                            name=heartbeat.WATCHDOG_NAME)
            time.sleep(max(1.0, interval))
    except KeyboardInterrupt:
        logger.info("Watchdog per Tastatur beendet.")
    finally:
        if process is not None and process.poll() is None:
            logger.info("Watchdog beendet den Dienst (PID %s).", process.pid)
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
        logger.info("Watchdog beendet.")
    return 0


def request_stop(data_dir: Path = DATA_DIR) -> Path:
    flag = heartbeat.ops_dir(data_dir) / STOP_FLAG
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text(_iso(), encoding="utf-8")
    return flag


# -------------------------------------------------------------------- status
def status(*, data_dir: Path = DATA_DIR, port: int = PORT,
           folder: Path | None = None) -> dict:
    """One payload for the terminal and the dashboard."""
    import preregistration

    payload = health(port)
    beat = heartbeat.read(data_dir)
    beat_age = heartbeat.age(data_dir)
    watchdog_beat = heartbeat.read(data_dir, name=heartbeat.WATCHDOG_NAME)
    watchdog_age = heartbeat.age(data_dir, name=heartbeat.WATCHDOG_NAME)
    lock = Path(data_dir) / "spreadwerk.lock"
    return {
        "version": __version__,
        "checked_at": _iso(),
        "port": port,
        "data_dir": str(data_dir),
        "service": {
            "running": payload is not None,
            "health": payload,
            "version_matches": bool(payload and payload.get("version") == __version__),
        },
        "last_tick": _from_epoch(beat.get("last_loop_at") if beat else None),
        "last_tick_age_s": round(beat_age, 1) if beat_age is not None else None,
        "heartbeat": beat,
        "watchdog": {
            "running": watchdog_age is not None and watchdog_age < 3 * WATCH_INTERVAL,
            "age_s": round(watchdog_age, 1) if watchdog_age is not None else None,
            "heartbeat": watchdog_beat,
        },
        "lock": {"present": lock.exists(), "size": lock.stat().st_size if lock.exists() else 0},
        "autostart": autostart_info(data_dir=data_dir, folder=folder),
        "preregistration": preregistration.status(data_dir, settings_path=ROOT / "config.toml"),
        "python": str(python_executable()),
    }


def doctor(*, data_dir: Path = DATA_DIR, port: int = PORT) -> list[dict]:
    """Cheap pre-flight checks with a pass/fail line each."""
    checks = []

    def add(name, ok, detail):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    add("Python", sys.version_info >= (3, 11), sys.version.split()[0])
    venv = (ROOT / ".venv" / "Scripts" / "python.exe").exists() or (ROOT / ".venv" / "bin" / "python").exists()
    add("Virtuelle Umgebung", venv, str(ROOT / ".venv"))
    add("Datenordner", Path(data_dir).is_dir(), str(data_dir))
    try:
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        probe = Path(data_dir) / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable = True
    except OSError:
        writable = False
    add("Schreibrechte", writable, "Datenordner beschreibbar" if writable else "keine Schreibrechte")
    free = shutil.disk_usage(Path(data_dir)).free / (1024 ** 3) if Path(data_dir).exists() else 0.0
    add("Speicher", free >= 0.5, f"{free:.1f} GB frei")
    add("Port frei oder Dienst läuft", health(port) is not None or not _port_busy(port),
        f"Port {port}")
    add("Vorab-Registrierung", preregistration_ok(data_dir), "siehe tools/preregister.py --status")
    return checks


def preregistration_ok(data_dir: Path) -> bool:
    import preregistration

    return bool(preregistration.verify(data_dir, settings_path=ROOT / "config.toml").get("verified"))


def _port_busy(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((HOST, port)) == 0
