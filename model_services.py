"""Bounded background workers serving research and live shadow signals."""
import inspect
import json
import logging
import os
from collections import deque
from contextlib import suppress
from datetime import UTC, datetime
from importlib.util import find_spec
from math import isfinite
from pathlib import Path
from queue import Empty, Full, Queue
import subprocess
from subprocess import PIPE, Popen, STDOUT, TimeoutExpired
import sys
import tempfile
from threading import Event, Lock, Thread
import time

from bot_inventory import apply_training_status, inventory
from market import MAX_AGE_SECONDS
from news_feed import (MAX_BATCH, MAX_NEWS_AGE, MAX_PENDING, MAX_SCORE_ROWS, NEWS_POLL_SECONDS, SCORE_FILE,
                       NewsFeeds, NewsScore, market_sentiment, read_news_scores, write_news_scores)
from news_labels import resolve as resolve_reactions, schedule as schedule_reactions
from model_features import LIVE_SYMBOLS
from sentiment_worker import VALID_FINBERT_LABELS, validate_finbert_corpus


ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger("spreadwerk.models")
VALID_SCOPES = ("core", "all_markets", "orderbook", "full_history")
FINBERT_TUNE_FILE = "finbert-tune-state.json"
FINBERT_TUNE_MIN_NEW = 30
FINBERT_TUNE_INTERVAL = 6 * 3600
MAX_FINBERT_LABELS = 2_000
FINBERT_REACTION_FILE = "finbert-reaction-labels.jsonl"
FINBERT_PENDING_FILE = "finbert-pending-reactions.json"
MAX_PENDING_REACTIONS = 240


def ml_python():
    local = ROOT / ".venv-ml" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(local if local.is_file() else sys.executable)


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
        self.basket_budget = 250.0
        self.live_thread = None
        self.train_thread = None
        self.sentiment_thread = None
        self.last_sec = None
        self.on_history_complete = None
        self.live_view = {"status": "idle", "mode": "SHADOW"}
        self._last_live_write = 0.0
        self._history_seq = 0
        self.history = {"status": "idle", "ledger": []}
        self.sentiment = {"status": "idle"}
        self.qwen = {"status": "idle"}
        self.qwen_thread = None
        self.suite = {"status": "idle", "percent": 0}
        self.suite_proc = None
        self.suite_thread = None
        self.suite_stopping = False
        self.suite_state_path = self.output / "train_all_state.json"
        self._last_provider_news_poll = 0.0
        self.news = deque(maxlen=32)
        self.headline_view = {}
        self.news_thread = None
        self.news_busy = False
        self.news_paused = Event()
        self.news_wake = Event()
        if os.environ.get("SPREADWERK_NEWS", "1") == "0":
            self.news_paused.set()
        self.news_scores = read_news_scores(self.output / SCORE_FILE)
        self.news_view = {"status": "idle", "sources": {}, "scored": 0, "checked_at": None}
        self._reaction_labels = self._read_reaction_labels()
        self._pending_reactions = self._read_pending_reactions()
        self._reaction_state_dirty = False
        self._finbert_tune = self._read_finbert_tune_state()
        self._invalid_reaction_count = None
        self.last_prices = {}
        self.price_seen = {}
        self._read_report()

    def _read_reaction_labels(self):
        path = self.output / FINBERT_REACTION_FILE
        rows = []
        try:
            for line in path.read_text(encoding="utf-8").splitlines()[-MAX_FINBERT_LABELS:]:
                item = json.loads(line)
                if (isinstance(item, dict) and isinstance(item.get("text"), str)
                        and item.get("label") in VALID_FINBERT_LABELS
                        and isinstance(item.get("published_at"), str)
                        and isinstance(item.get("available_at"), str)):
                    rows.append(item)
        except (OSError, ValueError):
            return []
        return rows

    def _read_pending_reactions(self):
        try:
            rows = json.loads((self.output / FINBERT_PENDING_FILE).read_text(encoding="utf-8"))
            if not isinstance(rows, list):
                return []
            resolved = {(row["digest"], row["symbol"]) for row in self._reaction_labels
                        if isinstance(row.get("digest"), str) and isinstance(row.get("symbol"), str)}
            pending = []
            for row in rows[-MAX_PENDING_REACTIONS:]:
                if not isinstance(row, dict) or not all(
                    isinstance(row.get(key), str) and row[key] for key in ("digest", "symbol", "text")
                ):
                    continue
                if (row["digest"], row["symbol"]) in resolved or not all(
                    type(row.get(key)) in (int, float) and isfinite(row[key])
                    for key in ("entry", "due", "published_at", "available_at")
                ):
                    continue
                if row["entry"] > 0 and 0 < row["published_at"] <= row["available_at"] <= row["due"]:
                    pending.append(row)
            return pending
        except (OSError, TypeError, ValueError):
            return []

    def _write_reaction_state(self):
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            labels = self.output / (FINBERT_REACTION_FILE + ".tmp")
            labels.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                        for item in self._reaction_labels) + "\n", encoding="utf-8")
            labels.replace(self.output / FINBERT_REACTION_FILE)
            pending = self.output / (FINBERT_PENDING_FILE + ".tmp")
            pending.write_text(json.dumps(self._pending_reactions), encoding="utf-8")
            pending.replace(self.output / FINBERT_PENDING_FILE)
            self._reaction_state_dirty = False
        except OSError:
            pass

    def _schedule_reactions(self, stories, fresh, now):
        with self.lock:
            rows = schedule_reactions(stories, fresh, self.last_prices, now=now, price_times=self.price_seen)
            if rows:
                self._pending_reactions = (self._pending_reactions + rows)[-MAX_PENDING_REACTIONS:]
                self._reaction_state_dirty = True
                self._write_reaction_state()

    def _settle_reactions(self, now):
        pending, labels = resolve_reactions(
            self._pending_reactions, self.last_prices, now=now, price_times=self.price_seen)
        if len(pending) == len(self._pending_reactions):
            return
        self._pending_reactions = pending
        if labels:
            start = self._reaction_count()
            batch = [{**row, "reaction_seq": start + index} for index, row in enumerate(labels, 1)]
            self._reaction_labels = (self._reaction_labels + batch)[-MAX_FINBERT_LABELS:]
        self._reaction_state_dirty = True

    def _resolve_reactions(self, now):
        with self.lock:
            if not self._news_cancelled():
                self._settle_reactions(now)
            if self._reaction_state_dirty:
                self._write_reaction_state()

    def _reaction_count(self):
        if not self._reaction_labels:
            return 0
        seq = self._reaction_labels[-1].get("reaction_seq")
        return seq if type(seq) is int and seq >= len(self._reaction_labels) else len(self._reaction_labels)

    def _read_finbert_tune_state(self):
        try:
            state = json.loads((self.output / FINBERT_TUNE_FILE).read_text(encoding="utf-8"))
            return {"tuned": max(0, int(state.get("tuned", 0))),
                    "attempt": max(0.0, float(state.get("attempt", 0)))}
        except (OSError, TypeError, ValueError):
            return {"tuned": 0, "attempt": 0.0}

    def _write_finbert_tune_state(self):
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            pending = self.output / (FINBERT_TUNE_FILE + ".tmp")
            pending.write_text(json.dumps(self._finbert_tune), encoding="utf-8")
            pending.replace(self.output / FINBERT_TUNE_FILE)
        except OSError:
            pass

    def _maybe_finetune_finbert(self):
        """Retrain FinBERT from mature price-reaction labels, even during training."""
        with self.lock:
            if (self.news_paused.is_set() or self.stopped.is_set()
                    or self.sentiment.get("status") == "running" or self.sentiment_proc is not None
                    or self.news_busy):
                return False
            threshold = self._finbert_tune["tuned"] + FINBERT_TUNE_MIN_NEW
            count = self._reaction_count()
            if count < threshold or count == self._invalid_reaction_count:
                return False
            if time.time() - self._finbert_tune["attempt"] < FINBERT_TUNE_INTERVAL:
                return False
            labels = list(self._reaction_labels)
        try:
            started = self.request_finbert_finetune(labels, reaction_count=count)
        except ValueError as exc:
            with self.lock:
                self._invalid_reaction_count = count
                self.news_view["tune_waiting_reason"] = str(exc)
            return False
        if started:
            with self.lock:
                self.news_view.pop("tune_waiting_reason", None)
                self._finbert_tune["attempt"] = time.time()
                self._write_finbert_tune_state()
        return started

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
        qwen_report = self._read_json("qwen_training_report.json")
        if report is not None:
            self.history["report"] = report
            self.history["status"] = "complete"
            if isinstance(report.get("cleanup"), dict):
                self.history["cleanup"] = report["cleanup"]
        if experimental is not None:
            self.history["experimental"] = experimental
        if orderbook is not None:
            self.history["orderbook"] = orderbook
        if qwen_report is not None and self.qwen.get("status") != "running":
            self.qwen = qwen_report
        finbert_val = self.output / "finbert-local" / "validation.json"
        if finbert_val.is_file() and self.sentiment.get("status") == "idle":
            try:
                manifest = json.loads(finbert_val.read_text(encoding="utf-8"))
                if isinstance(manifest, dict):
                    self.sentiment = {"status": "complete", "mode": "fine_tune", "manifest": manifest}
            except (OSError, ValueError):
                pass
        self.history["ledger"] = self._read_ledger(10)

    def start(self):
        if self.live_thread is None and (ml_python() != sys.executable or find_spec("lightgbm")):
            self.live_thread = Thread(target=self._live, daemon=True, name="ml-shadow")
            self.live_thread.start()
        if self.news_thread is None:
            if ml_python() != sys.executable or (find_spec("torch") and find_spec("transformers")):
                self.news_thread = Thread(target=self._news_loop, daemon=True, name="ml-news")
                self.news_thread.start()
            else:
                self.news_view["status"] = "model_unavailable"

    @staticmethod
    def _start_child(script, *args, **options):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # UTF-8 mode makes the child write UTF-8 to the pipes; Windows otherwise uses
        # the ANSI code page there, so a single umlaut in a progress line aborted the
        # reading thread with UnicodeDecodeError. ``errors="replace"`` keeps the
        # reader alive even if a foreign tool writes undecodable bytes.
        return Popen([ml_python(), "-X", "utf8", "-u", str(ROOT / script), *map(str, args)],
                     cwd=ROOT, text=True, encoding="utf-8", errors="replace",
                     creationflags=flags, **options)

    def _spawn(self, slot, script, *args, **options):
        with self.lock:
            if self.stopped.is_set():
                return None
            child = self._start_child(script, *args, **options)
            setattr(self, slot, child)
            return child

    def _save_live_shadow(self, live):
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            target = self.output / "live_shadow.json"
            pending = target.with_suffix(".tmp")
            pending.write_text(json.dumps(live, ensure_ascii=False, indent=2), encoding="utf-8")
            pending.replace(target)
        except (OSError, TypeError, ValueError):
            pass

    def _live(self):
        self.output.mkdir(parents=True, exist_ok=True)
        restarts = 0
        max_restarts = 5
        with (self.output / "shadow.log").open("a", encoding="utf-8") as log:
            while not self.stopped.is_set():
                child = None
                failed = False
                try:
                    child = self._spawn("live_proc", "model_live.py", "--ledger",
                                        self.output / "live_labels.jsonl",
                                        stdin=PIPE, stdout=PIPE, stderr=log)
                    if child is None:
                        return
                    while not self.stopped.is_set():
                        try:
                            row = self.live_queue.get(timeout=0.5)
                        except Empty:
                            if child.poll() is not None:
                                raise OSError("model_live process exited")
                            continue
                        child.stdin.write(json.dumps(row) + "\n")
                        child.stdin.flush()
                        line = child.stdout.readline()
                        if not line:
                            raise ValueError("model_live EOF")
                        result = json.loads(line)
                        result["ts"] = time.time()
                        with self.lock:
                            self.live_view = result
                        if result["ts"] - self._last_live_write > 60:
                            self._last_live_write = result["ts"]
                            self._save_live_shadow(dict(result))
                except (OSError, ValueError):
                    failed = True
                finally:
                    if child is not None:
                        self._terminate(child)
                        with self.lock:
                            if self.live_proc is child:
                                self.live_proc = None
                        if child.stdin is not None:
                            with suppress(OSError):
                                child.stdin.close()
                        if child.stdout is not None:
                            with suppress(OSError):
                                child.stdout.close()
                if not failed or self.stopped.is_set():
                    break
                if restarts >= max_restarts:
                    with self.lock:
                        self.live_view = {"status": "error", "mode": "SHADOW"}
                    break
                restarts += 1
                with self.lock:
                    self.live_view = {"status": "restarting", "mode": "SHADOW", "restarts": restarts}
                self.stopped.wait(3)

    def offer(self, frame, now):
        second = int(now)
        if second == self.last_sec or self.stopped.is_set():
            return
        self.last_sec = second
        quotes = list(frame)
        by_symbol = {row.get("symbol"): row for row in quotes if row.get("venue") == "Binance"}
        with self.lock:
            for symbol, row in by_symbol.items():
                if not symbol:
                    continue
                try:
                    bid, ask = float(row["bid"]), float(row["ask"])
                    observed = float(row["ts"])
                except (KeyError, TypeError, ValueError):
                    continue
                if (isfinite(bid) and isfinite(ask) and 0 < bid <= ask
                        and 0 <= now - observed <= MAX_AGE_SECONDS
                        and observed >= self.price_seen.get(symbol, 0)):
                    self.last_prices[symbol] = bid + (ask - bid) / 2
                    self.price_seen[symbol] = observed
            # Capture the first suitable quote while the news worker may be
            # blocked on RSS or inference. Persist outside the market loop.
            if self._pending_reactions and not self.news_paused.is_set():
                self._settle_reactions(now)
            if self.live_proc is None:
                return
            manual = tuple(self.news)
            automatic = self.news_scores if not self.news_paused.is_set() else ()
        markets = {}
        for symbol in LIVE_SYMBOLS:
            quote = by_symbol.get(symbol, {})
            scoped = tuple((item.available_at, item.score, item.confidence)
                           for item in market_sentiment(automatic, symbol, now=second))
            markets[symbol] = {
                "second": second, "sentiment": (manual if symbol == "BTC" else ()) + scoped,
                "multi_venue_quotes": len(quotes),
                **{key: quote[key] for key in ("source_ts", "bid", "ask", "bid_size", "ask_size") if key in quote},
            }
        data = {**markets["BTC"], "markets": markets}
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
            self._history_seq += 1
            run_seq = self._history_seq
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
                kwargs={"seq": run_seq},
                daemon=True,
                name="ml-study",
            )
            self.train_thread.start()
            return True

    def cancel_history(self):
        with self.lock:
            self._history_seq += 1
            proc = self.train_proc
            self.history.update(status="idle", message="Training abgebrochen.")
        self._terminate(proc)
        with self.lock:
            if self.train_proc is proc:
                self.train_proc = None
        return proc is not None

    def history_worker_alive(self):
        """True while the training thread can still publish status updates."""
        thread = self.train_thread
        return bool(thread is not None and thread.is_alive())

    def _history(self, scope="all_markets", all_models=True, live_quotes=(), *, seq=None):
        self.output.mkdir(parents=True, exist_ok=True)
        child = None
        with self.lock:
            run_seq = self._history_seq if seq is None else seq
            if self._history_seq != run_seq:
                return
        try:
            args = ["strategy_lab.py", "--output", self.output, "--data-dir", self.data_dir, "--scope", scope]
            if scope == "full_history":
                args.extend(("--basket-budget", self.basket_budget))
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
                with self.lock:
                    if self._history_seq != run_seq:
                        return
                if live_quotes and child.stdin is not None:
                    try:
                        child.stdin.write(json.dumps(list(live_quotes), allow_nan=False) + "\n")
                        child.stdin.flush()
                    except (OSError, ValueError):
                        pass
                    finally:
                        with suppress(OSError):
                            child.stdin.close()
                seen_complete = False
                if child.stdout is not None:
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
                                    if self._history_seq == run_seq:
                                        self.history["progress"] = payload
                                # The complete event is the last progress line. The
                                # report and the ledger entry are already written, so
                                # stop parsing but never block forever on a child that
                                # keeps the pipe open (or blocks on a full summary).
                                if payload.get("phase") == "complete":
                                    seen_complete = True
                                    break
                try:
                    result = child.wait(timeout=90)
                except TimeoutExpired:
                    log.write("Modellprozess reagiert nach dem letzten Ereignis nicht; "
                              "Prozess wird beendet.\n")
                    log.flush()
                    self._terminate(child)
                    with suppress(TimeoutExpired):
                        child.wait(timeout=10)
                    result = 0 if seen_complete else -1
                if child.stdout is not None:
                    with suppress(OSError):
                        child.stdout.close()
            completed_report = None
            callback = None
            with self.lock:
                if self._history_seq != run_seq:
                    return
                if result != 0:
                    self.history.update(status="error", message="Trainingslauf fehlgeschlagen. Details in data/models/train.log.")
                    return
                self._read_report()
                self.history["status"] = "complete"
                self.history["message"] = "Zeitlich getrennte Modellprüfung abgeschlossen."
                if isinstance(self.history.get("progress"), dict):
                    self.history["progress"] = {**self.history["progress"], "phase": "complete", "percent": 100}
                completed_report = self.history.get("report")
                callback = self.on_history_complete
            if callback is not None and isinstance(completed_report, dict):
                self._invoke_history_callback(callback, completed_report)
        except OSError:
            with self.lock:
                if self._history_seq == run_seq:
                    self.history.update(status="error", message="Python-Modellprozess konnte nicht gestartet werden.")
        except Exception as exc:
            # A dying reader thread must never leave the run marked as "running":
            # the autopilot waits on that status and would spin until its timeout.
            LOG.exception("Modellprüfung abgebrochen")
            with self.lock:
                if self._history_seq == run_seq:
                    self.history.update(status="error",
                                        message=f"Modellprüfung abgebrochen: {str(exc)[:300]}")
        finally:
            self._terminate(child)
            with self.lock:
                if self.train_proc is child:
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
            sentiment["news"] = self._news_status(time.time())
            qwen = dict(self.qwen)
            suite = self.suite_snapshot()
        return {"history": history, "live": live, "sentiment": sentiment, "qwen": qwen, "suite": suite}

    def news_headlines(self, limit=24):
        """Recent headlines with their causal FinBERT score, bounded and explicit."""
        with self.lock:
            scores = {item.digest: item for item in self.news_scores}
            rows = sorted((item for item in self.headline_view.values()
                           if not str(item["source"]).startswith(("NIM/", "AI/"))),
                          key=lambda item: item["published"], reverse=True)
            paused = self.news_paused.is_set()
            status = "paused" if paused else self.news_view.get("status", "idle")
            checked = self.news_view.get("checked_at")
            sources = dict(self.news_view.get("sources") or {})
        items = []
        for row in rows[:max(1, int(limit))]:
            score = scores.get(row["digest"])
            items.append({
                "text": row["text"], "source": row["source"], "published": row["published"],
                "symbols": list(row["symbols"]),
                "score": round(score.score, 4) if score else None,
                "confidence": round(score.confidence, 4) if score else None,
            })
        real_sources = {name: value for name, value in sources.items()
                        if not str(name).startswith(("NIM/", "AI/"))}
        return {"status": status, "paused": paused, "checked_at": checked,
                "sources": real_sources, "items": items, "active": len(items),
                "feeds": sum(1 for value in real_sources.values() if value in ("ok", "unchanged")),
                "generated_excluded": sum(1 for value in sources.values() if value in ("ok", "unchanged"))
                - sum(1 for value in real_sources.values() if value in ("ok", "unchanged"))}

    def _news_status(self, now):
        paused = self.news_paused.is_set()
        return {**self.news_view, "paused": paused,
                "status": "paused" if paused else self.news_view["status"],
                "active_scores": sum(0 <= now - item.available <= MAX_NEWS_AGE for item in self.news_scores)
                if not paused else 0,
                "labels": len(self._reaction_labels),
                "labels_total": self._reaction_count(),
                "next_tune_labels": self._finbert_tune.get("tuned", 0) + FINBERT_TUNE_MIN_NEW,
                "finetuned": self._finbert_tune.get("tuned", 0)}

    def set_news_paused(self, paused):
        if type(paused) is not bool:
            raise ValueError("Nachrichtenstatus muss ein Wahrheitswert sein.")
        with self.lock:
            if paused:
                self.news_paused.set()
            else:
                self.news_paused.clear()
            result = self._news_status(time.time())
        self.news_wake.set()
        return result

    def _news_cancelled(self):
        return self.stopped.is_set() or self.news_paused.is_set()

    def _news_loop(self):
        feeds, pending = NewsFeeds(), {}
        while not self.stopped.is_set():
            self.news_wake.clear()
            if not self.news_paused.is_set():
                self._poll_news(feeds, pending)
            self._maybe_finetune_finbert()
            self.news_wake.wait(NEWS_POLL_SECONDS)

    def _poll_news(self, feeds, pending, *, include_providers=False):
        stories, sources = feeds.collect(now=time.time(), cancelled=self._news_cancelled)
        now = time.time()
        should_poll_providers = include_providers or (
            isinstance(feeds, NewsFeeds)
            and (self.data_dir / "provider_profiles.json").is_file()
            and (now - self._last_provider_news_poll >= 300.0)
        )
        if should_poll_providers and not self._news_cancelled():
            self._last_provider_news_poll = now
            try:
                from finbert_provider_sync import collect_provider_headlines

                with self.lock:
                    prices_snap = dict(self.last_prices)
                provider_stories, provider_sources = collect_provider_headlines(
                    self.data_dir,
                    now=now,
                    last_prices=prices_snap,
                    recent_titles=tuple(item.text for item in stories),
                )
                # Provider bulletins are model-generated text. They are useful as a
                # status signal, but they are not journalism and must never become
                # FinBERT news labels or appear in the live news band.
                if provider_sources:
                    sources = {**sources, **provider_sources}
            except Exception:
                pass
        if stories:
            with self.lock:
                for story in stories:
                    self.headline_view[story.digest] = {
                        "digest": story.digest, "text": story.text, "source": story.source,
                        "published": story.published, "symbols": list(story.symbols),
                    }
                cutoff = now - MAX_NEWS_AGE
                self.headline_view = {key: value for key, value in self.headline_view.items()
                                      if value["published"] >= cutoff}
                if len(self.headline_view) > 60:
                    newest = sorted(self.headline_view.values(), key=lambda item: item["published"],
                                    reverse=True)[:60]
                    self.headline_view = {item["digest"]: item for item in newest}
        self._resolve_reactions(now)
        with self.lock:
            self.news_view.update(sources=sources, checked_at=now)
            archive = self.news_scores
            if self._news_cancelled():
                return
            seen = {item.digest for item in archive}
            pending.update((item.digest, item) for item in stories if item.digest not in seen)
            ranked = sorted((item for item in pending.values() if 0 <= now - item.published <= MAX_NEWS_AGE),
                            key=lambda item: item.published, reverse=True)[:MAX_PENDING]
            pending.clear()
            pending.update((item.digest, item) for item in ranked)
            if not pending:
                connected = any(status in ("ok", "unchanged") for status in sources.values())
                self.news_view["status"] = "ready" if connected else "source_unavailable"
                return
            if self.sentiment["status"] == "running" or self.sentiment_proc is not None:
                self.news_view["status"] = "waiting"
                return
            self.news_busy = True
            self.news_view["status"] = "scoring"
        try:
            state, fresh = self._score_news(ranked[:MAX_BATCH])
            with self.lock:
                self.news_view["status"] = state
            if not fresh or self._news_cancelled():
                return
            try:
                combined = write_news_scores(self.output / SCORE_FILE, archive + fresh, now=time.time())
            except OSError:
                # A locked disk must not block the live consumer or cause repeat inference.
                combined = (archive + fresh)[-MAX_SCORE_ROWS:]
                with self.lock:
                    self.news_view["status"] = "cache_unavailable"
            for item in fresh:
                pending.pop(item.digest, None)
            self._schedule_reactions(ranked[:MAX_BATCH], fresh, time.time())
            with self.lock:
                self.news_scores = combined
                self.news_view["scored"] += len(fresh)
        finally:
            with self.lock:
                self.news_busy = False

    def _score_news(self, stories):
        child = None
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            local_model = self.output / "finbert-local"
            args = ["--live-batch"]
            if (local_model / "validation.json").is_file():
                args.extend(("--model", local_model))
            request = [{"text": story.text, "published_at": datetime.fromtimestamp(story.published, UTC).isoformat()}
                       for story in stories]
            with (self.output / "finbert-news.log").open("w", encoding="utf-8") as log:
                child = self._spawn("sentiment_proc", "sentiment_worker.py", *args,
                                    stdin=PIPE, stdout=PIPE, stderr=log)
                if child is None:
                    return "idle", ()
                output, _ = child.communicate(json.dumps(request) + "\n", timeout=120)
            if child.returncode != 0:
                return "error", ()
            result = json.loads(output)
            if result.get("status") == "model_unavailable":
                return "model_unavailable", ()
            if result.get("status") != "complete" or len(result["scores"]) != len(stories):
                raise ValueError("Invalid FinBERT batch.")
            available = time.time()
            fresh = []
            for story, rating in zip(stories, result["scores"]):
                score, confidence = rating["score"], rating["confidence"]
                if (not all(type(value) in (float, int) and isfinite(value) for value in (score, confidence))
                        or not -1 <= score <= 1 or not 0 <= confidence <= 1):
                    raise ValueError("Invalid FinBERT score.")
                fresh.append(NewsScore(story.digest, story.source, story.published, available,
                                       story.symbols, score, confidence))
            return "ready", tuple(fresh)
        except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError, TimeoutExpired):
            return "error", ()
        finally:
            self._terminate(child)
            with self.lock:
                self.sentiment_proc = None

    def request_sentiment(self, text):
        with self.lock:
            if self.stopped.is_set() or self.news_busy or self.sentiment_proc is not None or self.sentiment["status"] == "running":
                return False
            self.sentiment = {"status": "running"}
            self.sentiment_thread = Thread(target=self._sentiment, args=(text,), daemon=True, name="ml-sentiment")
            self.sentiment_thread.start()
            return True

    def _sentiment(self, text):
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            args = []
            local_model = self.output / "finbert-local"
            if (local_model / "validation.json").is_file():
                args.extend(("--model", local_model))
            with (self.output / "finbert.log").open("w", encoding="utf-8") as log:
                child = self._spawn("sentiment_proc", "sentiment_worker.py", *args,
                                    stdin=PIPE, stdout=PIPE, stderr=log)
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

    def request_finbert_finetune(self, items, *, reaction_count=None):
        """Validate a labeled corpus and launch FinBERT CPU fine-tuning in a staging-cleaned worker."""
        validated, summary = validate_finbert_corpus(items)
        with self.lock:
            if self.stopped.is_set() or self.news_busy or self.sentiment_proc is not None or self.sentiment["status"] == "running":
                return False
            self.sentiment = {"status": "running", "mode": "fine_tune", **summary}
            self.sentiment_thread = Thread(
                target=self._finbert_finetune, args=(validated, reaction_count), daemon=True,
                name="ml-finbert-finetune",
            )
            self.sentiment_thread.start()
            return True

    def _finbert_finetune(self, items, reaction_count=None):
        """Fine-tune from a private temp corpus; no archive-staging lock is needed."""
        self.output.mkdir(parents=True, exist_ok=True)
        finetune_dir = self.output / "finbert-local"
        child = None
        cleanup = {"created": 0, "deleted": 0, "remaining": 0, "verified": False}
        try:
            with tempfile.TemporaryDirectory(prefix="finbert-corpus-", dir=self.output) as folder:
                temp_jsonl = Path(folder) / "labels.jsonl"
                candidate = Path(folder) / "model"
                temp_jsonl.write_text(
                    "\n".join(json.dumps(item, ensure_ascii=False) for item in items) + "\n",
                    encoding="utf-8",
                )
                cleanup = {"created": 1, "deleted": 0, "remaining": 0, "verified": False}
                with (self.output / "finbert-finetune.log").open("w", encoding="utf-8") as log:
                    baseline = ("--model", finetune_dir) if reaction_count is not None and (
                        finetune_dir / "validation.json").is_file() else ()
                    child = self._spawn(
                        "sentiment_proc", "sentiment_worker.py", "--fine-tune",
                        "--input", temp_jsonl, "--output", candidate, *baseline,
                        stdout=PIPE, stderr=log,
                    )
                    if child is None:
                        raise RuntimeError("FinBERT worker konnte nicht gestartet werden.")
                    output, _ = child.communicate(timeout=600)
                if child.returncode != 0:
                    raise ValueError("FinBERT fine-tuning failed")
                manifest = json.loads(output)
                promoted = reaction_count is None or manifest.get("beats_baselines") is True
                if promoted:
                    previous = Path(folder) / "previous"
                    if finetune_dir.exists():
                        finetune_dir.replace(previous)
                    try:
                        candidate.replace(finetune_dir)
                    except OSError:
                        if previous.exists():
                            previous.replace(finetune_dir)
                        raise
            cleanup.update(deleted=1, verified=not Path(folder).exists())
            with self.lock:
                if reaction_count is not None:
                    self._finbert_tune["tuned"] = reaction_count
                    self._write_finbert_tune_state()
                self.sentiment = {
                    "status": "complete", "mode": "fine_tune",
                    "manifest": {**manifest, "promoted": promoted}, "cleanup": cleanup,
                }
        except (OSError, ValueError, RuntimeError, TimeoutExpired):
            with self.lock:
                self.sentiment = {
                    "status": "error", "mode": "fine_tune", "cleanup": cleanup,
                    "message": "FinBERT Fine-Tuning fehlgeschlagen. Details in data/models/finbert-finetune.log.",
                }
        finally:
            self._terminate(child)
            with self.lock:
                self.sentiment_proc = None

    def request_qwen_training(self, *, role="fast_decision", base_model="", run_probe=False, blocking=False):
        """Train and bind the local Ollama Qwen model offline from Spreadwerk's local data."""
        with self.lock:
            if self.stopped.is_set() or self.qwen.get("status") == "running":
                return False
            self.qwen = {
                "status": "running",
                "offline_mode": True,
                "assigned_role": role,
                "message": "Lokales Qwen-Modell wird offline auf Spreadwerk-Daten trainiert…",
            }
        if blocking:
            self._run_qwen_training(role=role, base_model=base_model, run_probe=run_probe)
            return True
        with self.lock:
            self.qwen_thread = Thread(
                target=self._run_qwen_training,
                kwargs={"role": role, "base_model": base_model, "run_probe": run_probe},
                daemon=True,
                name="ml-qwen-offline",
            )
            self.qwen_thread.start()
        return True

    def _run_qwen_training(self, *, role="fast_decision", base_model="", run_probe=False):
        try:
            from qwen_trainer import train_local_qwen

            report = train_local_qwen(
                self.data_dir,
                role=role,
                base_model=base_model,
                run_probe=run_probe,
            )
            with self.lock:
                self.qwen = report
                self.history["ledger"] = self._read_ledger(10)
        except Exception as exc:
            with self.lock:
                self.qwen = {
                    "status": "error",
                    "offline_mode": True,
                    "message": f"Offline-Qwen-Training fehlgeschlagen: {str(exc)[:240]}",
                }

    def request_suite_training(self, *, scope="all_markets", max_markets=30):
        """Starts the full model suite (FinBERT, LightGBM, LSTM, PPO, orderbook, Qwen, review)."""
        if scope not in VALID_SCOPES:
            return False
        max_markets = max(1, min(int(max_markets or 30), 60))
        with self.lock:
            if self.stopped.is_set():
                return False
            if self.suite_proc is not None and self.suite_proc.poll() is None:
                return False
            self.output.mkdir(parents=True, exist_ok=True)
            labels = (
                ("finbert", "FinBERT · RSS + KI-News + CPU-Fine-Tuning"),
                ("lightgbm", "LightGBM · Walk-Forward"),
                ("lstm", "PyTorch LSTM + scikit-learn"),
                ("ppo", "FinRL / PPO"),
                ("orderbook", "Orderbuch-Mikrostruktur 1m"),
                ("qwen", "Qwen Lokal · Ollama-Adaption"),
                ("review", "KI-Trainer-Review"),
            )
            initial = {
                "status": "running",
                "percent": 0,
                "step": "",
                "step_index": 0,
                "steps_total": len(labels),
                "message": "Trainings-Suite wird gestartet.",
                "models": [
                    {"key": key, "label": label, "status": "pending", "detail": ""}
                    for key, label in labels
                ],
                "mode": "PAPER_ONLY",
            }
            try:
                self.suite_state_path.write_text(json.dumps(initial), encoding="utf-8")
            except OSError:
                pass
            self.suite = initial
            self.suite_stopping = False
            log_path = self.output / "train_all.log"
            cmd = [
                ml_python(), "-X", "utf8", "-u", str(ROOT / "tools" / "train_all_models.py"),
                "--data-dir", str(self.data_dir), "--scope", scope,
                "--max-markets", str(max_markets),
                "--state-file", str(self.suite_state_path),
            ]
            try:
                log = log_path.open("ab")
                log.write(f"\n=== Suite {datetime.now(UTC).isoformat()} scope={scope} ===\n".encode("utf-8"))
                creation = 0x00000200 if os.name == "nt" else 0
                self.suite_proc = subprocess.Popen(
                    cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, creationflags=creation,
                )
            except OSError as exc:
                self.suite = {"status": "error", "percent": 0, "message": f"Suite konnte nicht starten: {exc}"}
                return False
            finally:
                with suppress(Exception):
                    log.close()
            self.suite_thread = Thread(target=self._wait_suite, daemon=True, name="ml-suite")
            self.suite_thread.start()
        return True

    def _wait_suite(self):
        process = self.suite_proc
        if process is None:
            return
        code = process.poll()
        while code is None and not self.stopped.is_set():
            time.sleep(1.0)
            code = process.poll()
        if process.poll() is None:
            self._terminate(process)
            code = process.poll()
        state = self._read_suite_state()
        status = str(state.get("status") or "")
        if self.stopped.is_set() or self.suite_stopping:
            state = {**state, "status": "stopped", "message": "Trainings-Suite gestoppt.",
                     "finished_at": datetime.now(UTC).isoformat()}
        elif code == 0 and status == "complete":
            state = {**state, "status": "complete", "percent": 100}
        else:
            state = {**state, "status": "error", "message": state.get("message") or f"Suite beendet (Code {code})."}
        self._write_suite_state(state)
        with self.lock:
            self.suite = state
            self.suite_proc = None

    def _write_suite_state(self, state):
        try:
            self.suite_state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _terminate_tree(process):
        if process is None or process.poll() is not None:
            return
        if os.name == "nt":
            with suppress(OSError, subprocess.SubprocessError):
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                               capture_output=True, timeout=20)
        else:
            with suppress(OSError):
                process.terminate()

    @staticmethod
    def _suite_pid_alive(pid) -> bool:
        if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
            return False
        try:
            if os.name == "nt":
                check = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                                       capture_output=True, text=True, encoding="utf-8",
                                       errors="replace", timeout=10)
                return str(pid) in (check.stdout or "")
            os.kill(pid, 0)
            return True
        except (OSError, subprocess.SubprocessError):
            return False

    def _release_stale_suite_lock(self) -> bool:
        """Remove the single-flight lock left behind by a killed suite process."""
        path = self.output / "train_all.lock"
        try:
            info = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if self._suite_pid_alive(info.get("pid")):
            return False
        try:
            path.unlink()
        except OSError:
            return False
        return True

    def stop_suite(self):
        process = self.suite_proc
        if process is None or process.poll() is not None:
            self._release_stale_suite_lock()
            return False
        self.suite_stopping = True
        self._terminate_tree(process)
        with self.lock:
            state = self._read_suite_state() or dict(self.suite or {})
            state = {**state, "status": "stopped", "message": "Trainings-Suite gestoppt.",
                     "finished_at": datetime.now(UTC).isoformat()}
            self.suite = state
            self._write_suite_state(state)
        self._release_stale_suite_lock()
        return True

    def _read_suite_state(self):
        for _ in range(3):
            try:
                state = json.loads(self.suite_state_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = None
            if isinstance(state, dict) and state:
                return state
            time.sleep(0.02)
        return {}

    def suite_snapshot(self):
        state = self._read_suite_state()
        if state:
            self.suite = state
        else:
            state = dict(self.suite or {})
        if "bots" not in state:
            # Older state files predate the inventory; show it without claiming
            # that any bot was trained.
            state = {**state, "bots": apply_training_status(
                {"bots": inventory(self.data_dir)["bots"]}, {})}
        process = self.suite_proc
        if process is not None and process.poll() is None:
            state = {**state, "status": "running"}
        elif state.get("status") == "running" and state.get("run_id"):
            # The worker may have died without writing a final status (crash or
            # restart). Only report that when its recorded PID is really gone.
            try:
                info = json.loads((self.output / "train_all.lock").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                info = {}
            if not self._suite_pid_alive(info.get("pid")):
                state = {**state, "status": "aborted",
                         "message": "Lauf ohne aktiven Prozess beendet (Neustart oder Absturz)."}
        return state

    def refresh_news_now(self, *, include_providers=True):
        """Immediately poll RSS feeds and connected AI providers (e.g. NVIDIA NIM) for fresh headlines."""
        if self.stopped.is_set():
            return self._news_status(time.time())
        pending = {}
        self._poll_news(NewsFeeds(), pending, include_providers=include_providers)
        return self._news_status(time.time())

    def request_finbert_provider_training(self, *, use_provider=True, blocking=False):
        """Fetch latest RSS + provider headlines, enrich causal price-reaction labels, and fine-tune FinBERT."""
        if self.stopped.is_set():
            return {"started": False, "reason": "stopped"}
        try:
            from finbert_provider_sync import enrich_reaction_corpus_via_provider

            if not self.news_paused.is_set():
                self._poll_news(NewsFeeds(), {}, include_providers=use_provider)
            enrichment = enrich_reaction_corpus_via_provider(
                self.data_dir,
                min_labels=36,
                use_provider=use_provider,
            )
            with self.lock:
                self._reaction_labels = self._read_reaction_labels()
                count = self._reaction_count()
                labels = list(self._reaction_labels)
            if blocking:
                validated, summary = validate_finbert_corpus(labels)
                with self.lock:
                    self.sentiment = {"status": "running", "mode": "fine_tune", **summary}
                self._finbert_finetune(validated, count)
                return {"started": True, "enrichment": {k: v for k, v in enrichment.items() if k != "items"}}
            started = self.request_finbert_finetune(labels, reaction_count=count)
            return {"started": started, "enrichment": {k: v for k, v in enrichment.items() if k != "items"}}
        except Exception as exc:
            return {"started": False, "error": str(exc)[:240]}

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
        self.news_wake.set()
        suite = self.suite_proc
        if suite is not None and suite.poll() is None:
            state = self._read_suite_state() or dict(self.suite or {})
            state = {**state, "status": "stopped", "message": "Trainings-Suite durch Dienstende gestoppt.",
                     "finished_at": datetime.now(UTC).isoformat()}
            self.suite = state
            self._write_suite_state(state)
            self._terminate_tree(suite)
        with self.lock:
            children = self.train_proc, self.live_proc, self.sentiment_proc
            threads = self.train_thread, self.live_thread, self.sentiment_thread, self.news_thread, self.qwen_thread
            if self._reaction_state_dirty:
                self._write_reaction_state()
        for child in children:
            self._terminate(child)
        for thread in threads:
            if thread is not None:
                thread.join(timeout=3)
