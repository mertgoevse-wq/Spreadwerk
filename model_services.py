"""Bounded background workers serving research and live shadow signals."""
import inspect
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

from research_staging import ArchiveStaging


ROOT = Path(__file__).resolve().parent
VALID_SCOPES = ("core", "all_markets", "orderbook")
VALID_FINBERT_LABELS = frozenset({"positive", "neutral", "negative"})


def ml_python():
    local = ROOT / ".venv-ml" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(local if local.is_file() else sys.executable)


def _parse_iso_ts(value):
    if not isinstance(value, str):
        raise ValueError("Zeitstempel als ISO-8601-String erforderlich.")
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError("Zeitstempel ohne Zeitzone.")
    return instant.timestamp()


def validate_finbert_corpus(items):
    """Validate and chronologically order labeled texts for FinBERT fine-tuning."""
    if isinstance(items, (str, bytes)) or not hasattr(items, "__iter__"):
        raise ValueError("Korpus muss eine Liste von JSON-Objekten sein.")
    parsed = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Jeder Korpus-Eintrag muss ein JSON-Objekt sein.")
        text = item.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 2048:
            raise ValueError("Nachricht fehlt oder überschreitet 2048 Zeichen.")
        label = item.get("label")
        if not isinstance(label, str) or label.strip().lower() not in VALID_FINBERT_LABELS:
            raise ValueError("Label muss positive, neutral oder negative sein.")
        published_ts = _parse_iso_ts(item.get("published_at"))
        available_ts = _parse_iso_ts(item.get("available_at"))
        parsed.append((available_ts, max(published_ts, available_ts), {
            "text": text.strip(),
            "published_at": item["published_at"],
            "available_at": item["available_at"],
            "label": label.strip().lower(),
        }))
    parsed.sort(key=lambda row: row[0])
    seen = set()
    points = []
    for _, effective_ts, normalized in parsed:
        signature = " ".join(normalized["text"].casefold().split())
        if signature in seen:
            continue
        seen.add(signature)
        points.append((effective_ts, normalized))
    points.sort(key=lambda row: row[0])
    if len(points) < 30:
        raise ValueError("Mindestens 30 eigene, unterschiedlich formulierte, zeitgestempelte Labels erforderlich.")
    cut = len(points) * 4 // 5
    start = points[cut][0]
    train = [row for row in points if row[0] < start]
    test = [row for row in points if row[0] >= start]
    if len(train) < 20 or len(test) < 6 or len({row[1]["label"] for row in train}) < 2:
        raise ValueError("Trainings- und Prüfgruppe brauchen getrennte Zeiten und mehrere Trainingsklassen.")
    return [row[1] for row in points], {"total": len(points), "train": len(train), "test": len(test)}


class ModelServices:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.output = self.data_dir / "models"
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
        self.on_history_complete = None
        self.live_view = {"status": "idle", "mode": "SHADOW"}
        self._last_live_write = 0.0
        self.history = {"status": "idle", "ledger": []}
        self.sentiment = {"status": "idle"}
        self.news = deque(maxlen=32)
        self._read_report()

    def _read_json(self, filename):
        try:
            payload = json.loads((self.output / filename).read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else None
        except (OSError, ValueError):
            return None

    def _read_ledger(self, limit=10):
        ledger_path = self.output / "training_ledger.jsonl"
        if not ledger_path.is_file():
            return []
        try:
            lines = ledger_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        entries = []
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                item = json.loads(stripped)
            except ValueError:
                continue
            if isinstance(item, dict):
                entries.append(item)
        return entries[-limit:][::-1]

    def _read_report(self):
        report = self._read_json("crypto_daily.json")
        experimental = self._read_json("experimental-both.json")
        orderbook = self._read_json("crypto_orderbook_1m.json")
        if report is not None:
            self.history["report"] = report
            self.history["status"] = "complete"
            if isinstance(report.get("cleanup"), dict):
                self.history["cleanup"] = report["cleanup"]
        if experimental is not None:
            self.history["experimental"] = experimental
        if orderbook is not None:
            self.history["orderbook"] = orderbook
        self.history["ledger"] = self._read_ledger(10)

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
            child = self._spawn("live_proc", "model_live.py", "--ledger",
                                self.output / "live_labels.jsonl",
                                stdin=PIPE, stdout=PIPE, stderr=log)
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
        quotes = list(frame)
        quote = next((row for row in quotes if row.get("venue") == "Binance" and row.get("symbol") == "BTC"), {})
        with self.lock:
            news = tuple(self.news)
        data = {"second": second, "sentiment": news, "multi_venue_quotes": len(quotes)}
        data.update({key: quote[key] for key in ("source_ts", "bid", "ask", "bid_size", "ask_size") if key in quote})
        try:
            self.live_queue.put_nowait(data)
        except Full:
            pass

    def request_history(self, scope="all_markets", all_models=True, live_quotes=()):
        if scope not in VALID_SCOPES:
            raise ValueError(f"Unbekannter Modellumfang: {scope}")
        with self.lock:
            if self.stopped.is_set() or self.history["status"] == "running":
                return False
            self.history.update(
                status="running",
                scope=scope,
                all_models=bool(all_models),
                progress={
                    "type": "progress",
                    "phase": "starting",
                    "percent": 0,
                    "completed": 0,
                    "total": 0,
                    "current_market": None,
                },
                message="CPU-Modell wird auf getrennten Zeitfenstern geprüft.",
            )
            self.train_thread = Thread(
                target=self._history,
                args=(scope, bool(all_models), tuple(live_quotes)),
                daemon=True,
                name="ml-study",
            )
            self.train_thread.start()
            return True

    def _history(self, scope="all_markets", all_models=True, live_quotes=()):
        self.output.mkdir(parents=True, exist_ok=True)
        child = None
        try:
            args = ["strategy_lab.py", "--output", self.output, "--data-dir", self.data_dir, "--scope", scope]
            if all_models:
                args.append("--all-models")
            if live_quotes:
                args.append("--live-quotes-stdin")
            spawn_options = {"stdout": PIPE, "stderr": STDOUT}
            if live_quotes:
                spawn_options["stdin"] = PIPE
            with (self.output / "train.log").open("w", encoding="utf-8") as log:
                child = self._spawn("train_proc", *args, **spawn_options)
                if child is None:
                    return
                if live_quotes and child.stdin is not None:
                    try:
                        child.stdin.write(json.dumps(list(live_quotes), allow_nan=False) + "\n")
                        child.stdin.flush()
                    except (OSError, ValueError):
                        pass
                    finally:
                        try:
                            child.stdin.close()
                        except OSError:
                            pass
                if child.stdout is not None:
                    try:
                        for line in child.stdout:
                            log.write(line)
                            log.flush()
                            stripped = line.strip()
                            if stripped.startswith("{"):
                                try:
                                    payload = json.loads(stripped)
                                except ValueError:
                                    payload = None
                                if isinstance(payload, dict) and payload.get("type") == "progress":
                                    with self.lock:
                                        self.history["progress"] = payload
                    finally:
                        child.stdout.close()
                result = child.wait()
            completed_report = None
            callback = None
            with self.lock:
                if result != 0:
                    self.history.update(status="error", message="Trainingslauf fehlgeschlagen. Details in data/models/train.log.")
                    return
                self._read_report()
                self.history["message"] = "Zeitlich getrennte Modellprüfung abgeschlossen."
                if isinstance(self.history.get("progress"), dict):
                    self.history["progress"] = {**self.history["progress"], "phase": "complete", "percent": 100}
                completed_report = self.history.get("report")
                callback = self.on_history_complete
            if callback is not None and isinstance(completed_report, dict):
                self._invoke_history_callback(callback, completed_report)
        except OSError:
            with self.lock:
                self.history.update(status="error", message="Python-Modellprozess konnte nicht gestartet werden.")
        finally:
            self._terminate(child)
            with self.lock:
                self.train_proc = None

    @staticmethod
    def _invoke_history_callback(callback, report):
        try:
            params = [
                param for param in inspect.signature(callback).parameters.values()
                if param.kind in (
                    inspect.Parameter.POSITIONAL_ONLY,
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    inspect.Parameter.VAR_POSITIONAL,
                )
            ]
            if params:
                callback(report)
            else:
                callback()
        except Exception:
            pass

    def snapshot(self):
        with self.lock:
            live = dict(self.live_view)
            if live.get("ts", 0) and time.time() - live["ts"] > 5:
                live.update(status="waiting", action="HOLD")
            history = dict(self.history)
            sentiment = dict(self.sentiment)
        if live.get("ts") and time.time() - self._last_live_write > 60:
            self._last_live_write = time.time()
            try:
                self.output.mkdir(parents=True, exist_ok=True)
                target = self.output / "live_shadow.json"
                pending = target.with_suffix(".tmp")
                pending.write_text(json.dumps(live, ensure_ascii=False, indent=2), encoding="utf-8")
                pending.replace(target)
            except (OSError, TypeError, ValueError):
                pass
        return {"history": history, "live": live, "sentiment": sentiment}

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

    def request_finbert_finetune(self, items):
        """Validate a labeled corpus and launch FinBERT CPU fine-tuning in a staging-cleaned worker."""
        validated, summary = validate_finbert_corpus(items)
        with self.lock:
            if self.stopped.is_set() or self.sentiment["status"] == "running":
                return False
            self.sentiment = {"status": "running", "mode": "fine_tune", **summary}
            self.sentiment_thread = Thread(
                target=self._finbert_finetune, args=(validated,), daemon=True, name="ml-finbert-finetune",
            )
            self.sentiment_thread.start()
            return True

    def _finbert_finetune(self, items):
        self.output.mkdir(parents=True, exist_ok=True)
        finetune_dir = self.output / "finbert-local"
        staging = ArchiveStaging(self.data_dir)
        child = None
        try:
            with staging.run(), staging.archive() as temp_jsonl:
                temp_jsonl.write_text(
                    "\n".join(json.dumps(item, ensure_ascii=False) for item in items) + "\n",
                    encoding="utf-8",
                )
                with (self.output / "finbert-finetune.log").open("w", encoding="utf-8") as log:
                    child = self._spawn(
                        "sentiment_proc",
                        "sentiment_worker.py",
                        "--fine-tune",
                        "--input",
                        temp_jsonl,
                        "--output",
                        finetune_dir,
                        stdout=PIPE,
                        stderr=log,
                    )
                    if child is None:
                        return
                    output, _ = child.communicate(timeout=600)
            cleanup = staging.audit()
            if child.returncode != 0:
                raise ValueError("FinBERT fine-tuning failed")
            manifest = json.loads(output)
            with self.lock:
                self.sentiment = {
                    "status": "complete",
                    "mode": "fine_tune",
                    "manifest": manifest,
                    "cleanup": cleanup,
                }
        except (OSError, ValueError, RuntimeError, TimeoutExpired):
            cleanup = staging.audit()
            with self.lock:
                self.sentiment = {
                    "status": "error",
                    "mode": "fine_tune",
                    "cleanup": cleanup,
                    "message": "FinBERT Fine-Tuning fehlgeschlagen. Details in data/models/finbert-finetune.log.",
                }
        finally:
            self._terminate(child)
            with self.lock:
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
