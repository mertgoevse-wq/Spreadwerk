"""One-second, causal LightGBM shadow worker. Raw snapshots stay in memory."""
from collections import Counter, deque
from statistics import median
from time import perf_counter
import json
import math
import sys

from model_features import BUY, Bar, FeatureGuard, HOLD, Indicators, LABELS, Sentiment, SentimentCursor, label, prediction
from strategy_lab import fit_lightgbm, model_predict


HORIZON = 12
MIN_LABELS = 180
HURDLE_BPS = 36  # Binance regular spot (10) + 8 bps modeled slippage, both legs


class LiveFeatures:
    def __init__(self):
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
        bar = Bar(timestamp - 1, timestamp, price, price, price, price, bid_size + ask_size,
                  (ask - bid) / price * 10_000, (bid_size - ask_size) / (bid_size + ask_size))
        news = (Sentiment(*item) for item in row.get("sentiment", ()))
        features = self.indicators.add(bar, SentimentCursor(news).at(timestamp))
        if self.pending:
            oldest_time, oldest_features, entry_price = self.pending[0]
            if timestamp == oldest_time + HORIZON + 1:
                self.pending.popleft()
                self.examples.append((oldest_time, oldest_features, label(entry_price, price, HURDLE_BPS), timestamp))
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
            self.probes.append((perf_counter() - start) * 1000)
            return self.status("shadow", direction, confidence)
        status = "hold_only" if self.test and self.test["unique_labels"] == 1 else "collecting"
        return self.status(status, HOLD, 0)

    def fit(self):
        left = MIN_LABELS * 3 // 4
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
                "latency_ms": round(median(self.probes), 4) if self.probes else None, "mode": "SHADOW"}


def main():
    state = LiveFeatures()
    for line in sys.stdin:
        try:
            result = state.observe(json.loads(line))
        except (TypeError, ValueError, KeyError):
            result = state.status("waiting", HOLD, 0)
        print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
