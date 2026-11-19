"""One-second, causal LightGBM shadow worker. Raw snapshots stay in memory."""
import argparse
from collections import Counter, deque
import os
from statistics import median
from time import perf_counter
import json
import math
import sys

from model_features import BUY, Bar, FeatureGuard, HOLD, Indicators, LABELS, LIVE_SYMBOLS, Sentiment, SentimentCursor, label, prediction
from regime import classify_regime, gate_signal
from strategy_lab import fit_lightgbm, model_predict


HORIZON = max(10, int(os.environ.get("SPREADWERK_HORIZON_SECONDS", "300")))
MIN_LABELS = 180
HURDLE_BPS = 36  # Binance regular spot (10) + 8 bps modeled slippage, both legs


class LiveFeatures:
    def __init__(self, ledger=None, *, regime_gate=True):
        self.ledger = ledger
        self.regime_gate = regime_gate
        self.ledger_written = 0
        self.previous = None
        self.indicators = Indicators()
        self.pending = deque()
        self.examples = []
        self.model = None
        self.guard = None
        self.test = None
        self.samples = 0
        self.labeled = 0
        self.di_blocked = 0
        self.multi_venue_quotes = 0
        self.prices = deque(maxlen=240)
        self.regime = None
        self.regime_blocked = 0
        self.probes = deque(maxlen=64)

    def observe(self, row):
        if "multi_venue_quotes" in row:
            raw_count = row["multi_venue_quotes"]
            if (isinstance(raw_count, (int, float)) and not isinstance(raw_count, bool)
                    and math.isfinite(raw_count) and raw_count >= 0):
                self.multi_venue_quotes = int(raw_count)
        timestamp = int(row["second"])
        source_ts = float(row.get("source_ts") or 0)
        if not source_ts or not -1 <= timestamp - source_ts <= 3:
            return self.status("waiting", HOLD, 0)
        bid, ask, bid_size, ask_size = (float(row[k]) for k in ("bid", "ask", "bid_size", "ask_size"))
        if (not all(math.isfinite(value) and value > 0 for value in (bid, ask, bid_size, ask_size))
                or ask < bid or (self.previous is not None and timestamp <= self.previous)):
            return self.status("waiting", HOLD, 0)
        if self.previous is not None and self.previous + 1 != timestamp:
            self.indicators = Indicators()
            self.pending.clear()
        self.previous = timestamp
        self.samples += 1
        price = (ask + bid) / 2
        self.prices.append(price)
        bar = Bar(timestamp - 1, timestamp, price, price, price, price, bid_size + ask_size,
                  (ask - bid) / price * 10_000, (bid_size - ask_size) / (bid_size + ask_size))
        news = (Sentiment(*item) for item in row.get("sentiment", ()))
        features = self.indicators.add(bar, SentimentCursor(news).at(timestamp))
        if self.pending:
            oldest_time, oldest_features, entry_price = self.pending[0]
            if timestamp == oldest_time + HORIZON + 1:
                self.pending.popleft()
                label_value = label(entry_price, price, HURDLE_BPS)
                self.examples.append((oldest_time, oldest_features, label_value, timestamp))
                self._write_ledger(oldest_time, oldest_features, label_value, entry_price, price)
                self.labeled += 1
            if self.pending and self.pending[-1][2] is None:
                last_time, last_features, _ = self.pending.pop()
                self.pending.append((last_time, last_features, price))
        if features is not None:
            self.pending.append((timestamp, features, None))
        if len(self.examples) >= MIN_LABELS:
            self.fit()
        if self.model is not None and features is not None and self.test["unique_labels"] > 1:
            start = perf_counter()
            direction, confidence = prediction(model_predict(self.model, [features])[0])
            if self.guard is not None and direction == BUY and self.guard.is_outlier(features):
                direction = HOLD
                self.di_blocked += 1
            if self.regime_gate:
                self.regime = classify_regime(self.prices)
                _, reason = gate_signal(LABELS[direction], self.regime)
                if reason is not None:
                    direction = HOLD
                    self.regime_blocked += 1
            self.probes.append((perf_counter() - start) * 1000)
            return self.status("shadow", direction, confidence)
        status = "hold_only" if self.test and self.test["unique_labels"] == 1 else "collecting"
        return self.status(status, HOLD, 0)

    def fit(self):
        if len(self.examples) < HORIZON + MIN_LABELS:
            return
        # Purge the whole label horizon: training rows must mature before the
        # first test entry, otherwise a 300 s label can leak into the test fold.
        left = HORIZON + MIN_LABELS * 3 // 4
        test = self.examples[left:]
        training = [row for row in self.examples[:left] if row[3] < test[0][0]]
        if len(training) < 50:
            return
        labels = [row[2] for row in training]
        train_features = [row[1] for row in training]
        guard = FeatureGuard().fit(train_features)
        model = fit_lightgbm(train_features, labels, rounds=24)
        outputs = model_predict(model, [row[1] for row in test])
        self.guard = guard
        self.model = model
        self.test = {
            "train_rows": len(training), "test_rows": len(test), "unique_labels": len(set(labels)),
            "label_counts": {LABELS[k]: v for k, v in Counter(labels).items()},
            "accuracy_pct": round(100 * sum(prediction(output)[0] == row[2]
                                          for output, row in zip(outputs, test)) / len(test), 2),
            "hold_accuracy_pct": round(100 * sum(row[2] == HOLD for row in test) / len(test), 2),
        }
        # Retain only model/metrics and the short in-flight feature window.
        self.examples.clear()

    def status(self, state, action, confidence):
        return {"status": state, "action": LABELS[action], "confidence": round(confidence, 4),
                "samples": self.samples, "labeled": self.labeled, "di_blocked": self.di_blocked,
                "validation": self.test, "multi_venue_quotes": self.multi_venue_quotes,
                "discriminative": bool(self.test and self.test.get("unique_labels", 0) > 1),
                "not_discriminative": bool(self.test and self.test.get("unique_labels", 0) <= 1),
                "horizon_seconds": HORIZON,
                "latency_ms": round(median(self.probes), 4) if self.probes else None, "mode": "SHADOW",
                "regime": self.regime, "regime_blocked": self.regime_blocked}

    def _write_ledger(self, timestamp, features, label_value, entry_price, price):
        if not self.ledger or self.ledger_written >= 250_000:
            return
        try:
            if self.ledger.stat().st_size > 40 * 1024 * 1024:
                return
        except OSError:
            pass
        try:
            self.ledger.parent.mkdir(parents=True, exist_ok=True)
            clean_features = []
            for value in features:
                try:
                    number = float(value)
                    clean_features.append(number if math.isfinite(number) else None)
                except (TypeError, ValueError):
                    clean_features.append(None)
            with self.ledger.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({
                    "ts": timestamp, "horizon": HORIZON, "label": LABELS[label_value],
                    "entry_price": entry_price, "exit_price": price,
                    "features": clean_features,
                }, allow_nan=False) + "\n")
            self.ledger_written += 1
        except (OSError, TypeError, ValueError):
            pass


def main():
    parser = argparse.ArgumentParser(description="Spreadwerk Live-Schattenmodell")
    parser.add_argument("--ledger", type=str, default=None)
    args = parser.parse_args()
    from pathlib import Path
    state = LiveFeatures(Path(args.ledger) if args.ledger else None)
    markets = {"BTC": state, **{symbol: LiveFeatures() for symbol in LIVE_SYMBOLS if symbol != "BTC"}}
    for line in sys.stdin:
        try:
            data = json.loads(line)
            if "markets" in data:
                views = {symbol: market.observe(data["markets"].get(symbol, {"second": data["second"]}))
                         for symbol, market in markets.items()}
                result = {**views["BTC"], "markets": views}
            else:
                result = state.observe(data)
        except (TypeError, ValueError, KeyError):
            result = state.status("waiting", HOLD, 0)
        print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
