"""Causal feature calculation shared by archived bars and current books."""
from collections import deque
from dataclasses import dataclass
from math import isfinite, log, sqrt


FEATURES = (
    "return_1", "return_5", "return_20", "ema_gap", "macd", "atr", "rsi",
    "volume_delta", "spread_bps", "book_imbalance", "sentiment", "confidence",
    "trend_20_60", "close_vs_ema50", "donchian_pos_20", "donchian_pos_60",
    "vol_ratio", "ret_60", "sharpe_20", "drawdown_60",
)
SELL, HOLD, BUY = range(3)
LABELS = ("SELL", "HOLD", "BUY")
LIVE_SYMBOLS = ("BTC", "ETH", "SOL")
MISSING = float("nan")


@dataclass(frozen=True)
class Bar:
    start: int
    end: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    spread_bps: float = MISSING
    imbalance: float = MISSING

    def __post_init__(self):
        prices = self.open, self.high, self.low, self.close
        if (self.start < 0 or self.end <= self.start
                or not all(isfinite(price) and price > 0 for price in prices)
                or not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high
                or not (isfinite(self.volume) and self.volume >= 0)):
            raise ValueError("Ungültige Zeitreihe oder Kerze")


@dataclass(frozen=True)
class Sentiment:
    available_at: float
    score: float
    confidence: float


class SentimentCursor:
    def __init__(self, observations=()):
        self.future = deque(sorted(observations, key=lambda item: item.available_at))
        self.current = deque()

    def at(self, timestamp):
        while self.future and self.future[0].available_at <= timestamp:
            self.current.append(self.future.popleft())
        while self.current and timestamp - self.current[0].available_at > 6 * 3600:
            self.current.popleft()
        weighted = total = confidence = 0.0
        for item in self.current:
            decay = 2 ** (-(timestamp - item.available_at) / 3600)
            weighted += decay * item.confidence * item.score
            confidence += decay * item.confidence
            total += decay
        if total == 0:
            return MISSING, MISSING
        return weighted / total, confidence / total


class Indicators:
    def __init__(self):
        self.closes = deque(maxlen=61)
        self.highs_20 = deque(maxlen=20)
        self.lows_20 = deque(maxlen=20)
        self.highs_60 = deque(maxlen=60)
        self.lows_60 = deque(maxlen=60)
        self.returns = deque(maxlen=20)
        self.volume = None
        self.fast = self.slow = self.ema20 = self.ema50 = self.ema60 = None
        self.atr = self.atr50 = self.gain = self.loss = None
        self.seen = 0

    @staticmethod
    def _smooth(previous, value, alpha):
        return value if previous is None else previous + alpha * (value - previous)

    def add(self, bar, sentiment=(MISSING, MISSING)):
        prior = self.closes[-1] if self.closes else bar.close
        change = bar.close - prior
        self.fast = self._smooth(self.fast, bar.close, 2 / 13)
        self.slow = self._smooth(self.slow, bar.close, 2 / 27)
        self.ema20 = self._smooth(self.ema20, bar.close, 2 / 21)
        self.ema50 = self._smooth(self.ema50, bar.close, 2 / 51)
        self.ema60 = self._smooth(self.ema60, bar.close, 2 / 61)
        range_ = max(bar.high - bar.low, abs(bar.high - prior), abs(bar.low - prior))
        self.atr = self._smooth(self.atr, range_, 1 / 14)
        self.atr50 = self._smooth(self.atr50, range_, 1 / 50)
        self.gain = self._smooth(self.gain, max(change, 0), 1 / 14)
        self.loss = self._smooth(self.loss, max(-change, 0), 1 / 14)
        rsi = self.gain / (self.gain + self.loss) if self.gain + self.loss else 0.5
        volume_delta = log(bar.volume + 1) - log(self.volume + 1) if self.volume is not None else 0.0
        self.volume = bar.volume
        if self.closes:
            self.returns.append(log(bar.close / prior))
        self.closes.append(bar.close)
        self.highs_20.append(bar.high)
        self.lows_20.append(bar.low)
        self.highs_60.append(bar.high)
        self.lows_60.append(bar.low)
        self.seen += 1
        if self.seen < 26:
            return None
        ret_20 = log(bar.close / self.closes[-21])
        high_20 = max(self.highs_20)
        low_20 = min(self.lows_20)
        span_20 = high_20 - low_20
        donchian_pos_20 = (bar.close - low_20) / span_20 if span_20 > 0 else 0.5
        high_60 = max(self.highs_60)
        low_60 = min(self.lows_60)
        span_60 = high_60 - low_60
        donchian_pos_60 = (bar.close - low_60) / span_60 if span_60 > 0 else 0.5
        vol_ratio = self.atr / self.atr50 if self.atr50 > 0 else 1.0
        ret_60 = log(bar.close / self.closes[0])
        n_ret = len(self.returns)
        mean_ret = sum(self.returns) / n_ret
        vol_20 = sqrt(sum((ret - mean_ret) ** 2 for ret in self.returns) / n_ret) * sqrt(n_ret)
        sharpe_20 = ret_20 / vol_20 if vol_20 > 1e-12 else 0.0
        drawdown_60 = (bar.close - high_60) / high_60
        return (
            log(bar.close / self.closes[-2]), log(bar.close / self.closes[-6]),
            ret_20, (bar.close - self.slow) / bar.close,
            (self.fast - self.slow) / bar.close, self.atr / bar.close, rsi,
            volume_delta, bar.spread_bps, bar.imbalance, *sentiment,
            (self.ema20 - self.ema60) / bar.close,
            (bar.close - self.ema50) / bar.close,
            donchian_pos_20,
            donchian_pos_60,
            vol_ratio,
            ret_60,
            sharpe_20,
            drawdown_60,
        )


def label(entry, exit, hurdle_bps):
    change = exit / entry - 1
    threshold = hurdle_bps / 10_000
    return BUY if change > threshold else SELL if change < -threshold else HOLD


def causal_examples(bars, horizon, hurdle_bps, observations=()):
    indicators = Indicators()
    sentiment = SentimentCursor(observations)
    for i, bar in enumerate(bars):
        row = indicators.add(bar, sentiment.at(bar.end))
        last = i + 1 + horizon
        if row is not None and last < len(bars):
            yield i, row, label(bars[i + 1].open, bars[last].open, hurdle_bps), last


def prediction(probabilities, minimum=0.48):
    selected = max(range(len(probabilities)), key=probabilities.__getitem__)
    confidence = float(probabilities[selected])
    return (selected if confidence >= minimum else HOLD), confidence


class FeatureGuard:
    """FreqAI-inspired Dissimilarity Index guard using training feature z-distances."""

    def __init__(self, threshold=3.5):
        if isinstance(threshold, bool):
            raise ValueError("Dissimilarity threshold must be a finite non-negative number.")
        threshold_val = float(threshold)
        if not isfinite(threshold_val) or threshold_val < 0:
            raise ValueError("Dissimilarity threshold must be a finite non-negative number.")
        self.threshold = threshold_val
        self.means = ()
        self.stds = ()

    @staticmethod
    def _finite_float(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if isfinite(number) else None

    def fit(self, rows):
        rows_list = list(rows)
        if not rows_list:
            self.means = ()
            self.stds = ()
            return self
        width = max((len(row) for row in rows_list), default=0)
        means = []
        stds = []
        for idx in range(width):
            values = []
            for row in rows_list:
                if idx < len(row):
                    num = self._finite_float(row[idx])
                    if num is not None:
                        values.append(num)
            if not values:
                means.append(0.0)
                stds.append(0.0)
            else:
                mean = sum(values) / len(values)
                variance = sum((val - mean) ** 2 for val in values) / len(values)
                means.append(mean)
                stds.append(sqrt(variance))
        self.means = tuple(means)
        self.stds = tuple(stds)
        return self

    def score(self, row) -> float:
        if not self.means:
            return 0.0
        sq_sum = 0.0
        count = 0
        for idx, (mean, std) in enumerate(zip(self.means, self.stds)):
            if std <= 1e-12 or idx >= len(row):
                continue
            val = self._finite_float(row[idx])
            if val is None:
                continue
            z = (val - mean) / std
            sq_sum += z * z
            count += 1
        if count == 0:
            return 0.0
        return sqrt(sq_sum / count)

    def is_outlier(self, row, threshold=None) -> bool:
        limit = self.threshold if threshold is None else float(threshold)
        return self.score(row) > limit
