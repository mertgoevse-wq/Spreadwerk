"""Bounded background workers serving research and live shadow signals."""
import json
import os
from collections import deque
from datetime import datetime
from pathlib import Path
from queue import Empty, Full, Queue
import subprocess
from subprocess import PIPE, Popen, STDOUT, TimeoutExpired
import sys
from threading import Event, Lock, Thread
import time


ROOT = Path(__file__).resolve().parent


def ml_python():
    local = ROOT / ".venv-ml" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(local if local.is_file() else sys.executable)


class ModelServices:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.output = data_dir / "models"
        self.lock = Lock()
        self.stopped = Event()
        self.live_queue = Queue(maxsize=2)
        self.live_proc = None
        self.train_proc = None
        self.sentiment_proc = None
        self.live_thread = None
        self.train_thread = None
        self.sentiment_thread = None
        self.last_sec = None
        self.live_view = {"status": "idle", "mode": "SHADOW"}
        self.history = {"status": "idle"}
        self.sentiment = {"status": "idle"}
        self.news = deque(maxlen=32)
        self._read_report()

    def _read_report(self):
        try:
            report = json.loads((self.output / "crypto_daily.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.history["report"] = report
        self.history["status"] = "complete"

    def start(self):
        if self.live_thread is None and ml_python() != sys.executable:
            self.live_thread = Thread(target=self._live, daemon=True, name="ml-shadow")
            self.live_thread.start()

    @staticmethod
    def _start_child(script, *args, **options):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return Popen([ml_python(), "-u", str(ROOT / script), *map(str, args)], cwd=ROOT,
                     text=True, encoding="utf-8", creationflags=flags, **options)

    def _spawn(self, slot, script, *args, **options):
        with self.lock:
            if self.stopped.is_set():
                return None
            child = self._start_child(script, *args, **options)
            setattr(self, slot, child)
            return child

    def _live(self):
        self.output.mkdir(parents=True, exist_ok=True)
        with (self.output / "shadow.log").open("a", encoding="utf-8") as log:
            child = self._spawn("live_proc", "model_live.py", stdin=PIPE, stdout=PIPE, stderr=log)
            if child is None:
                return
            try:
                while not self.stopped.is_set():
                    try:
                        row = self.live_queue.get(timeout=0.5)
                    except Empty:
                        continue
                    child.stdin.write(json.dumps(row) + "\n")
                    child.stdin.flush()
                    result = json.loads(child.stdout.readline())
                    result["ts"] = time.time()
                    with self.lock:
                        self.live_view = result
            except (OSError, ValueError):
                if not self.stopped.is_set():
                    with self.lock:
                        self.live_view = {"status": "error", "mode": "SHADOW"}
            finally:
                self._terminate(child)
                child.stdin.close()
                child.stdout.close()

    def offer(self, frame, now):
        second = int(now)
        if self.live_proc is None or second == self.last_sec or self.stopped.is_set():
            return
        self.last_sec = second
        quote = next((row for row in frame if row["venue"] == "Binance" and row["symbol"] == "BTC"), {})
        with self.lock:
            news = tuple(self.news)
        data = {"second": second, "sentiment": news}
        data.update({key: quote[key] for key in ("source_ts", "bid", "ask", "bid_size", "ask_size") if key in quote})
        try:
            self.live_queue.put_nowait(data)
        except Full:
            pass

    def request_history(self):
        with self.lock:
            if self.stopped.is_set() or self.history["status"] == "running":
                return False
            self.history.update(status="running", message="CPU-Modell wird auf getrennten Zeitfenstern geprüft.")
            self.train_thread = Thread(target=self._history, daemon=True, name="ml-study")
            self.train_thread.start()
            return True

    def _history(self):
        self.output.mkdir(parents=True, exist_ok=True)
        try:
            with (self.output / "train.log").open("w", encoding="utf-8") as log:
                child = self._spawn("train_proc", "strategy_lab.py", "--output", self.output,
                                    stdout=log, stderr=STDOUT)
                if child is None:
                    return
                result = child.wait()
            with self.lock:
                if result != 0:
                    self.history.update(status="error", message="Trainingslauf fehlgeschlagen. Details in data/models/train.log.")
                    return
                self._read_report()
                self.history["message"] = "Zeitlich getrennte Modellprüfung abgeschlossen."
        except OSError:
            with self.lock:
                self.history.update(status="error", message="Python-Modellprozess konnte nicht gestartet werden.")
        finally:
            self.train_proc = None

    def snapshot(self):
        with self.lock:
            live = dict(self.live_view)
            if live.get("ts", 0) and time.time() - live["ts"] > 5:
                live.update(status="waiting", action="HOLD")
            return {"history": dict(self.history), "live": live, "sentiment": dict(self.sentiment)}

    def request_sentiment(self, text):
        with self.lock:
            if self.stopped.is_set() or self.sentiment["status"] == "running":
                return False
            self.sentiment = {"status": "running"}
            self.sentiment_thread = Thread(target=self._sentiment, args=(text,), daemon=True, name="ml-sentiment")
            self.sentiment_thread.start()
            return True

    def _sentiment(self, text):
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            with (self.output / "finbert.log").open("w", encoding="utf-8") as log:
                child = self._spawn("sentiment_proc", "sentiment_worker.py", stdin=PIPE, stdout=PIPE, stderr=log)
                if child is None:
                    return
                output, _ = child.communicate(json.dumps({"text": text}) + "\n", timeout=240)
            if child.returncode != 0:
                raise ValueError("FinBERT worker failed")
            score = json.loads(output)
            available = datetime.fromisoformat(score["available_at"]).timestamp()
            with self.lock:
                self.news.append((available, score["score"], score["confidence"]))
                self.sentiment = {"status": "complete", **score}
        except (OSError, ValueError, KeyError, TimeoutExpired):
            with self.lock:
                self.sentiment = {"status": "error", "message": "FinBERT fehlgeschlagen. Details in data/models/finbert.log."}
        finally:
            self._terminate(self.sentiment_proc)
            self.sentiment_proc = None

    @staticmethod
    def _terminate(process):
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except TimeoutExpired:
                process.kill()

    def stop(self):
        self.stopped.set()
        with self.lock:
            children = self.train_proc, self.live_proc, self.sentiment_proc
            threads = self.train_thread, self.live_thread, self.sentiment_thread
        for child in children:
            self._terminate(child)
        for thread in threads:
            if thread is not None:
                thread.join(timeout=3)
