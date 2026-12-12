"""Start the offline demo and prove that a fresh account is empty.

Used by CI and by hand after a change to the demo path.  The script removes
only generated files in ``demo/`` (SQLite ledgers, locks, caches) and never
touches ``data/``.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8798
GENERATED = ("*.db", "*.db-wal", "*.db-shm", "*.json", "*.lock")


def reset_demo(folder: Path) -> None:
    for pattern in GENERATED:
        for path in folder.glob(pattern):
            try:
                path.unlink()
            except OSError:
                pass
    for name in ("ops", "autopilot", "swarm"):
        target = folder / name
        if target.is_dir():
            for child in target.glob("*"):
                try:
                    child.unlink()
                except OSError:
                    pass


def main() -> int:
    folder = ROOT / "demo"
    folder.mkdir(parents=True, exist_ok=True)
    reset_demo(folder)
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "app.py"), "--demo", "--port", str(PORT)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    try:
        health = None
        for _ in range(60):
            time.sleep(0.5)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/health",
                                            timeout=2) as response:
                    health = json.load(response)
                break
            except OSError:
                continue
        if health is None:
            print("Demo antwortet nicht.", file=sys.stderr)
            return 1
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/dashboard",
                                    timeout=60) as response:
            state = json.load(response)
        paper = state.get("paper_live") or {}
        positions = paper.get("position_count")
        opened = paper.get("opened_total")
        cash = paper.get("cash_eur")
        print(f"Demo {health.get('version')} · demo={health.get('demo')} · "
              f"cash={cash} · positionen={positions} · trades={opened}")
        problems = []
        if health.get("demo") is not True:
            problems.append("Health meldet keinen Demo-Modus.")
        if health.get("paper_only") is not True:
            problems.append("Health meldet PAPER_ONLY nicht.")
        if positions != 0:
            problems.append(f"Positionen statt 0: {positions}")
        if opened != 0:
            problems.append(f"Trades statt 0: {opened}")
        if problems:
            for problem in problems:
                print(problem, file=sys.stderr)
            return 1
        print("DEMO_OK")
        return 0
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


if __name__ == "__main__":
    raise SystemExit(main())
