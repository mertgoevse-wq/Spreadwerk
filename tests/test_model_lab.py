import importlib.util
import io
import json
import math
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import model_data
import model_experiments
import strategy_lab
from model_advisor import training_review
from model_features import (
    BUY,
    FEATURES,
    HOLD,
    LABELS,
    SELL,
    Bar,
    FeatureGuard,
    Indicators,
    Sentiment,
    SentimentCursor,
    causal_examples,
)
from model_live import LiveFeatures
from model_portfolio import Portfolio, Risk
from model_services import ModelServices, validate_finbert_corpus
from providers import ProviderConfig, ProviderError, chat_completion, fetch_models
from research_staging import ArchiveStaging
from strategy_lab import fixed_trend, folds


_HAS_ML_DEPS = all(
    importlib.util.find_spec(pkg) is not None
    for pkg in ("lightgbm", "torch", "sklearn", "stable_baselines3")
)

RULES = {"step": "0.001", "min_base": "0.001", "min_quote": "5"}


def series(length):
    return [Bar(i + 1, i + 2, 100 + i, 101 + i, 99 + i, 100 + i, 1_000 + i)
            for i in range(length)]


def daily_bars(length=250, start_ts=1_700_000_000, base_price=100.0):
    day = model_data.DAY
    start_ts = (start_ts // day) * day
    bars = []
    for idx in range(length):
        ts = start_ts + idx * day
        close = base_price + 12.0 * math.sin(idx / 5.0) + 0.08 * idx
        open_price = close - 0.8 * math.cos(idx / 4.0)
        high = max(open_price, close) + 1.5
        low = min(open_price, close) - 1.5
        bars.append(Bar(ts, ts + day, round(open_price, 4), round(high, 4),
                        round(low, 4), round(close, 4), 1_500.0 + idx))
    return bars


class ModelLabTests(unittest.TestCase):
    def test_future_orderbook_and_news_do_not_rewrite_prior_features(self):
        bars = series(100)
        original = list(causal_examples(bars, 4, 40))
        changed = list(causal_examples(
            bars[:50] + [replace(item, imbalance=0.99, spread_bps=999) for item in bars[50:]],
            4, 40, [Sentiment(55, 0.8, 0.9)]))
        self.assertEqual(repr(original[:23]), repr(changed[:23]))
        self.assertEqual(changed[34][1][10], 0.8 * 0.9 * 2 ** (-(61 - 55) / 3600)
                         / (2 ** (-(61 - 55) / 3600)))

    def test_baseline_and_temporal_folds_end_without_future_overlap(self):
        windows = list(folds(350))
        self.assertEqual(windows[0][0], 175)
        self.assertEqual(windows[-1][1], 350)
        bars = series(100)
        self.assertEqual(fixed_trend(bars, 95, 95)[95], BUY)
        self.assertEqual(fixed_trend(bars[:95] + [replace(bars[95], close=194)], 95, 95)[95], BUY)

    def test_fees_position_cap_and_drawdown_lock(self):
        account = Portfolio(RULES, Risk())
        self.assertEqual(account.execute(BUY, 100), BUY)
        self.assertGreaterEqual(float(account.cash), 12.5)
        account.observe(50)
        self.assertTrue(account.locked)
        self.assertEqual(LABELS[account.execute(HOLD, 49)], "SELL")
        self.assertEqual(account.execute(BUY, 50), HOLD)
        self.assertEqual(account.summary(50)["round_trips"], 1)

    def test_live_gaps_cannot_produce_a_matured_label(self):
        from model_live import HORIZON

        live = LiveFeatures()
        inputs = {"bid": 100, "ask": 101, "bid_size": 2, "ask_size": 3}
        for second in range(100, 120):
            live.observe({**inputs, "second": second, "source_ts": second})
        self.assertFalse(live.examples)
        # A gap resets the pending window; no label may mature across it.
        live.observe({**inputs, "second": 500, "source_ts": 500})
        self.assertFalse(live.examples)
        for second in range(501, 501 + HORIZON + 120):
            live.observe({**inputs, "second": second, "source_ts": second})
        self.assertGreater(live.labeled, 0)

    def test_live_label_ledger_is_persisted_as_valid_json(self):
        from model_live import HORIZON

        with TemporaryDirectory() as folder:
            ledger = Path(folder) / "labels.jsonl"
            live = LiveFeatures(ledger)
            for second in range(100, 100 + HORIZON + 160):
                live.observe({"second": second, "source_ts": second, "bid": 100.0,
                              "ask": 100.1, "bid_size": 2.0, "ask_size": 2.0})
            lines = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line]
            self.assertGreater(len(lines), 0)
            self.assertEqual(lines[-1]["horizon"], HORIZON)
            self.assertIsInstance(lines[-1]["features"], list)

    def test_sentiment_decay_has_no_future_news(self):
        cursor = SentimentCursor([Sentiment(10, -1.0, 0.8), Sentiment(3_610, 1.0, 0.8)])
        self.assertEqual(cursor.at(10), (-0.8, 0.8))
        self.assertAlmostEqual(cursor.at(3_610)[0], 0.8 / 3)

    @patch("providers._request_json")
    def test_anthropic_messages_and_model_pagination(self, request):
        request.return_value = {"content": [{"type": "text", "text": "HOLD"}]}
        config = ProviderConfig("https://api.anthropic.com/v1", "demo", api_key="placeholder", protocol="anthropic")
        self.assertEqual(chat_completion(config, [{"role": "system", "content": "Rules"},
                                                   {"role": "user", "content": "State"}]), "HOLD")
        args, kwargs = request.call_args
        self.assertEqual(args[1], "/messages")
        self.assertEqual(kwargs["protocol"], "anthropic")
        self.assertIn(b'"system": "Rules"', kwargs["payload"])
        request.side_effect = [{"data": [{"id": "a"}], "last_id": "a", "has_more": True},
                               {"data": [{"id": "b"}], "has_more": False}]
        self.assertEqual(fetch_models(config.base_url, protocol="anthropic"), [{"id": "a"}, {"id": "b"}])

    def test_multi_market_discovery_validation_and_staging_cleanup(self):
        bars = daily_bars(240)
        start, end = bars[0].start, bars[-1].end

        def fake_fetch(url, *, timeout=8, max_bytes=16_777_216):
            if "exchangeInfo" in url:
                return json.dumps({
                    "symbols": [
                        {
                            "symbol": "BTCEUR", "quoteAsset": "EUR", "status": "TRADING",
                            "isSpotTradingAllowed": True,
                            "filters": [
                                {"filterType": "LOT_SIZE", "stepSize": "0.00001", "minQty": "0.00001"},
                                {"filterType": "NOTIONAL", "minNotional": "5.0"},
                            ],
                        },
                        {
                            "symbol": "SOLEUR", "quoteAsset": "EUR", "status": "TRADING",
                            "isSpotTradingAllowed": True,
                            "filters": [
                                {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                                {"filterType": "MIN_NOTIONAL", "minNotional": "5.0"},
                            ],
                        },
                        {
                            "symbol": "BTCUSDT", "quoteAsset": "USDT", "status": "TRADING",
                            "isSpotTradingAllowed": True,
                            "filters": [
                                {"filterType": "LOT_SIZE", "stepSize": "0.001", "minQty": "0.001"},
                                {"filterType": "NOTIONAL", "minNotional": "5.0"},
                            ],
                        },
                        {
                            "symbol": "ADAEUR", "quoteAsset": "EUR", "status": "BREAK",
                            "isSpotTradingAllowed": True,
                            "filters": [
                                {"filterType": "LOT_SIZE", "stepSize": "0.1", "minQty": "0.1"},
                                {"filterType": "NOTIONAL", "minNotional": "5.0"},
                            ],
                        },
                    ]
                }).encode("utf-8")
            if "data-api.binance.vision" in url and "symbol=BTCEUR" in url:
                rows = [[b.start * 1000, str(b.open), str(b.high), str(b.low), str(b.close), str(b.volume)] for b in bars]
                # Inject duplicate, negative volume, and invalid OHLC rows to verify cleaning
                rows.append(rows[0])
                rows.append([bars[5].start * 1000, "100", "105", "95", "101", "-1"])
                rows.append([bars[6].start * 1000, "100", "105", "102", "101", "10"])
                return json.dumps(rows).encode("utf-8")
            if "data-api.binance.vision" in url:
                raise OSError("Binance endpoint unreachable for fallback pair")
            if "api.kraken.com" in url:
                if "pair=SOLEUR" in url:
                    return json.dumps({
                        "error": [],
                        "result": {
                            "SOLEUR": [[b.start, str(b.open), str(b.high), str(b.low), str(b.close), "100", str(b.volume), 10]
                                       for b in bars],
                            "last": bars[-1].start,
                        },
                    }).encode("utf-8")
                return json.dumps({"error": ["EQuery:Unknown asset pair"]}).encode("utf-8")
            if "api.exchange.coinbase.com" in url and "XRP-EUR" in url:
                # Coinbase format: [time, low, high, open, close, volume]
                return json.dumps([[b.start, b.low, b.high, b.open, b.close, b.volume] for b in bars]).encode("utf-8")
            if "www.bitstamp.net" in url and "linkeur" in url:
                return json.dumps({
                    "data": {"ohlc": [
                        {"timestamp": str(b.start), "open": str(b.open), "high": str(b.high),
                         "low": str(b.low), "close": str(b.close), "volume": str(b.volume)}
                        for b in bars
                    ]}
                }).encode("utf-8")
            if "api.bitvavo.com" in url and "ETH-EUR" in url:
                return json.dumps([[b.start * 1000, b.open, b.high, b.low, b.close, b.volume] for b in bars]).encode("utf-8")
            raise OSError("not found")

        with TemporaryDirectory() as folder, patch("model_data._fetch_bytes", side_effect=fake_fetch):
            base = Path(folder)
            with ArchiveStaging(base).run() as staging:
                discovered = model_data.discover_binance_eur_symbols(staging=staging)
                self.assertEqual(list(discovered.keys()), ["BTCEUR", "SOLEUR"])

                for venue, symbol in (("Binance", "BTCEUR"), ("Kraken", "SOLEUR"),
                                      ("Coinbase", "XRPEUR"), ("Bitstamp", "LINKEUR"), ("Bitvavo", "ETHEUR")):
                    parsed = model_data.venue_daily_bars(venue, symbol, start, end, staging=staging)
                    self.assertEqual(len(parsed), len(bars), f"{venue} {symbol}")
                    self.assertTrue(all(a.end == b.start for a, b in zip(parsed, parsed[1:])))
                self.assertEqual(model_data.venue_daily_bars("Binance", "MISSINGEUR", start, end, staging=staging), [])

                live_quotes = [
                    {"venue": "Binance", "symbol": "BTC", "bid": 100.0, "ask": 100.1, "bid_size": 3.0, "ask_size": 1.0},
                    {"venue": "Bitvavo", "symbol": "ETH", "bid": 50.0, "ask": 50.1, "bid_size": 1.0, "ask_size": 1.0},
                ]
                dataset, realtime_summary, venues_covered = model_data.multi_market_dataset(
                    scope="core", staging=staging, live_quotes=live_quotes,
                )
                self.assertEqual(set(dataset.keys()), {"BTCEUR", "ETHEUR", "SOLEUR", "XRPEUR", "LINKEUR"})
                self.assertEqual(venues_covered, ["Binance", "Kraken", "Coinbase", "Bitstamp", "Bitvavo"])
                self.assertAlmostEqual(realtime_summary["BTCEUR"]["imbalance"], 0.5)
                self.assertGreater(realtime_summary["BTCEUR"]["spread_bps"], 0.0)

            audit = staging.audit()
            self.assertTrue(audit["verified"])
            self.assertEqual(audit["remaining"], 0)
            self.assertGreater(audit["created"], 0)
            self.assertEqual(audit["deleted"], audit["created"])
            self.assertFalse(list((base / ".research-staging").glob("run-*")))

    def test_train_all_pipeline_staging_cleanup_and_artifact_gc(self):
        bars = daily_bars(250)
        dataset = {"BTCEUR": (bars, RULES), "SOLEUR": (daily_bars(250, base_price=40.0), RULES)}
        realtime = {"BTCEUR": {"venues": ["Binance"], "quote_count": 1, "spread_bps": 9.995, "imbalance": 0.25}}
        venues = ["Binance", "Kraken"]

        class DummyLGBM:
            def model_to_string(self):
                return "dummy-lightgbm-model-v1"

        def fake_predict(_model, rows):
            return [[0.15, 0.25, 0.60] if idx % 3 == 0 else [0.60, 0.25, 0.15] if idx % 3 == 1 else [0.15, 0.70, 0.15]
                    for idx, _ in enumerate(rows)]

        def fake_lstm(_bars, _rows, _train, test, directory, tag, *, rules=None, risk=None):
            artifact = f"{tag}.lstm.pt"
            (Path(directory) / artifact).write_bytes(b"lstm")
            actions = {row[0] + 1: BUY if idx % 2 == 0 else HOLD for idx, row in enumerate(test)}
            return {"engine": "PyTorch LSTM + scikit-learn", "epochs": 5, "artifact": artifact}, actions

        def fake_ppo(_bars, _rules, _train_rows, test_rows, directory, tag, *, strict_finrl=False, risk=None):
            artifact = f"{tag}.ppo.zip"
            (Path(directory) / artifact).write_bytes(b"ppo")
            actions = {row[0] + 1: BUY if idx % 4 == 0 else HOLD for idx, row in enumerate(test_rows)}
            return {"engine": "FinRL DRLAgent · Stable-Baselines3 PPO", "training_steps": 8192, "artifact": artifact}, actions

        with TemporaryDirectory() as folder:
            data_dir = Path(folder)
            models_dir = data_dir / "models"
            models_dir.mkdir(parents=True)
            # Pre-seed stale unreferenced artifacts that GC must delete.
            stale_files = [
                models_dir / "stale01.lightgbm.txt",
                models_dir / "stale01.lstm.pt",
                models_dir / "stale01.ppo.zip",
            ]
            for stale in stale_files:
                stale.write_text("stale", encoding="utf-8")

            events = []
            with (
                patch("strategy_lab.multi_market_dataset", return_value=(dataset, realtime, venues)),
                patch("strategy_lab.fit_lightgbm", return_value=DummyLGBM()),
                patch("strategy_lab.model_predict", side_effect=fake_predict),
                patch("model_experiments.lstm_fit", side_effect=fake_lstm),
                patch("model_experiments.ppo_fit", side_effect=fake_ppo),
            ):
                report = strategy_lab.run(
                    models_dir, scope="core", train_all=True, data_dir=data_dir,
                    live_quotes=[{"venue": "Binance", "symbol": "BTC", "bid": 100, "ask": 100.1,
                                  "bid_size": 2, "ask_size": 1}],
                    progress=events.append,
                )

            self.assertEqual(report["status"], "complete")
            self.assertEqual(report["scope"], "core")
            self.assertEqual(report["venues_covered"], venues)
            self.assertEqual(report["realtime_context"], realtime)
            self.assertEqual([m["symbol"] for m in report["markets"]], ["BTCEUR", "SOLEUR"])
            self.assertEqual(report["deep_models"]["market"], "BTCEUR")
            self.assertTrue(report["cleanup"]["verified"])
            self.assertEqual(report["cleanup"]["remaining"], 0)
            self.assertGreaterEqual(report["cleanup"]["created"], 3)
            self.assertEqual(report["cleanup"]["deleted"], report["cleanup"]["created"])
            self.assertEqual(report["cleanup"]["artifact_gc_deleted"], 3)
            for stale in stale_files:
                self.assertFalse(stale.exists())
            self.assertTrue((models_dir / "crypto_daily.json").is_file())
            self.assertTrue((models_dir / "experimental-both.json").is_file())
            self.assertTrue((models_dir / report["markets"][0]["artifact"]).is_file())
            self.assertTrue((models_dir / report["deep_models"]["lstm"]["artifact"]).is_file())
            self.assertTrue((models_dir / report["deep_models"]["ppo"]["artifact"]).is_file())
            phases = [event["phase"] for event in events]
            for expected in ("discovering", "lightgbm", "lstm", "ppo", "cleanup", "complete"):
                self.assertIn(expected, phases)
            self.assertEqual(events[-1]["percent"], 100.0)

    @unittest.skipUnless(_HAS_ML_DEPS, "requires lightgbm, torch, sklearn, and stable_baselines3")
    def test_train_all_pipeline_real_ml_backends_on_synthetic_bars(self):
        bars = daily_bars(250)
        dataset = {"BTCEUR": (bars, RULES)}
        with TemporaryDirectory() as folder:
            data_dir = Path(folder)
            models_dir = data_dir / "models"
            with patch("strategy_lab.multi_market_dataset", return_value=(dataset, {}, ["Binance"])):
                report = strategy_lab.run(models_dir, scope="core", train_all=True, data_dir=data_dir)
            self.assertTrue(report["cleanup"]["verified"])
            self.assertEqual(report["cleanup"]["remaining"], 0)
            self.assertIn("LightGBM", report["models_trained"])
            self.assertIn("PyTorch LSTM", report["models_trained"])
            self.assertTrue((models_dir / report["deep_models"]["lstm"]["artifact"]).is_file())
            self.assertTrue((models_dir / report["deep_models"]["ppo"]["artifact"]).is_file())

    def test_live_features_multi_venue_and_model_services_reports(self):
        live = LiveFeatures()
        live.observe({"second": 100, "source_ts": 100, "bid": 100, "ask": 101,
                      "bid_size": 2, "ask_size": 3, "multi_venue_quotes": 14})
        self.assertEqual(live.multi_venue_quotes, 14)
        live.observe({"second": 101, "source_ts": 101, "bid": 100, "ask": 101,
                      "bid_size": 2, "ask_size": 3, "multi_venue_quotes": True})
        self.assertEqual(live.multi_venue_quotes, 14)
        self.assertEqual(live.status("collecting", HOLD, 0.5)["multi_venue_quotes"], 14)

        with TemporaryDirectory() as folder:
            data_dir = Path(folder)
            models_dir = data_dir / "models"
            models_dir.mkdir()
            (models_dir / "crypto_daily.json").write_text(
                json.dumps({"status": "complete", "cleanup": {"verified": True, "remaining": 0}}),
                encoding="utf-8",
            )
            (models_dir / "experimental-both.json").write_text(json.dumps({"market": "BTCEUR"}), encoding="utf-8")
            (models_dir / "crypto_orderbook_1m.json").write_text(json.dumps({"status": "complete"}), encoding="utf-8")
            services = ModelServices(data_dir)
            snap = services.snapshot()
            self.assertEqual(snap["history"]["status"], "complete")
            self.assertEqual(snap["history"]["cleanup"], {"verified": True, "remaining": 0})
            self.assertEqual(snap["history"]["experimental"], {"market": "BTCEUR"})
            self.assertEqual(snap["history"]["orderbook"], {"status": "complete"})

        base_dt = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
        items = [
            {
                "text": f"Unique market headline {idx} signals directional shift",
                "published_at": (base_dt + timedelta(hours=idx)).isoformat(),
                "available_at": (base_dt + timedelta(hours=idx, minutes=5)).isoformat(),
                "label": "positive" if idx % 2 == 0 else "negative",
            }
            for idx in range(30)
        ]
        normalized, summary = validate_finbert_corpus(items)
        self.assertEqual(len(normalized), 30)
        self.assertEqual(summary, {"total": 30, "train": 24, "test": 6})
        with self.assertRaises(ValueError):
            validate_finbert_corpus(items[:10])

    def test_feature_guard_di_outlier_blocking_in_strategy_and_live(self):
        guard = FeatureGuard(threshold=3.5)
        normal_rows = [[float(i % 4), 10.0 + (i % 3) * 0.5, 1.0] for i in range(40)]
        guard.fit(normal_rows)
        self.assertFalse(guard.is_outlier([1.5, 10.5, 1.0]))
        self.assertTrue(guard.is_outlier([1.5, 150.0, 1.0]))
        self.assertGreater(guard.score([1.5, 150.0, 1.0]), 3.5)
        # Constant feature column & NaN handling
        self.assertEqual(guard.score([1.5, float("nan"), 999.0]), 0.0)
        with self.assertRaises(ValueError):
            FeatureGuard(threshold=-1.0)
        with self.assertRaises(ValueError):
            FeatureGuard(threshold=True)

        # Strategy evaluation downgrades BUY -> HOLD on DI outlier bars and records di_blocked_signals
        base_bars = daily_bars(240)
        smooth_bars = [
            replace(bar, spread_bps=8.0 + (idx % 5) * 0.4, imbalance=0.05 * ((idx % 3) - 1))
            for idx, bar in enumerate(base_bars)
        ]
        # Inject extreme spread_bps and price spike into the final fold while keeping OHLC valid
        outlier_idx = 225
        spike_close = smooth_bars[outlier_idx].close * 4.0
        smooth_bars[outlier_idx] = replace(
            smooth_bars[outlier_idx],
            open=spike_close * 0.99,
            high=spike_close * 1.05,
            low=spike_close * 0.98,
            close=spike_close,
            spread_bps=4500.0,
            imbalance=0.99,
        )

        with TemporaryDirectory() as folder:
            out_dir = Path(folder)

            class DummyLGBM:
                def model_to_string(self):
                    return "dummy-di-model"

            with (
                patch("strategy_lab.fit_lightgbm", return_value=DummyLGBM()),
                patch("strategy_lab.model_predict", side_effect=lambda _m, r: [[0.05, 0.10, 0.85] for _ in r]),
            ):
                market = strategy_lab.evaluate(
                    smooth_bars,
                    RULES,
                    strategy_lab.PROFILE["crypto_daily"],
                    out_dir,
                    name="BTCEUR",
                )

        self.assertGreater(market["di_blocked_signals"], 0)
        self.assertIsNotNone(market["data_from"])
        self.assertIsNotNone(market["data_until"])
        last_fold = market["folds"][-1]
        self.assertGreater(last_fold["di_blocked_signals"], 0)
        self.assertGreater(last_fold["signals"].get("HOLD", 0), 0)
        self.assertGreater(last_fold["signals"].get("BUY", 0), 0)

        # LiveFeatures fits FeatureGuard and blocks outlier BUY -> HOLD while incrementing di_blocked
        live = LiveFeatures(regime_gate=False)
        with (
            patch("model_live.fit_lightgbm", return_value=object()),
            patch("model_live.model_predict", side_effect=lambda _m, r: [[0.05, 0.10, 0.85] for _ in r]),
        ):
            from model_live import HORIZON
            end = 100 + 2 * HORIZON + 300
            for sec in range(100, end):
                cycle = (sec // 14) % 2
                mid = 100.0 + (2.0 if cycle else 0.0) + 0.01 * (sec % 5)
                half_spread = 0.05 + (sec % 4) * 0.005
                res = live.observe({
                    "second": sec,
                    "source_ts": sec,
                    "bid": mid - half_spread,
                    "ask": mid + half_spread,
                    "bid_size": 2.0 + (sec % 3),
                    "ask_size": 2.0 + ((sec + 1) % 3),
                })
            self.assertEqual(res["status"], "shadow")
            self.assertEqual(res["action"], "BUY")

            # Feed an extreme outlier quote (massive spread_bps and price shock)
            blocked = live.observe({
                "second": end,
                "source_ts": end,
                "bid": 100.0,
                "ask": 220.0,
                "bid_size": 100.0,
                "ask_size": 0.01,
            })
            self.assertEqual(blocked["action"], "HOLD")
            self.assertGreaterEqual(blocked["di_blocked"], 1)

    def test_training_ledger_recording_and_model_services_integration(self):
        bars = daily_bars(240)
        dataset = {"BTCEUR": (bars, RULES)}
        realtime = {"BTCEUR": {"venues": ["Binance"], "quote_count": 2, "spread_bps": 10.0, "imbalance": 0.1}}
        live_quotes = [
            {"venue": "Binance", "symbol": "BTC", "bid": 100.0, "ask": 100.1, "bid_size": 2.0, "ask_size": 2.0, "ts": 1_700_000_100},
            {"venue": "Bitvavo", "symbol": "BTC", "bid": 100.05, "ask": 100.15, "bid_size": 2.0, "ask_size": 2.0, "ts": 1_700_000_250},
        ]

        class DummyLGBM:
            def model_to_string(self):
                return "dummy-ledger-lgbm"

        with TemporaryDirectory() as folder:
            data_dir = Path(folder)
            models_dir = data_dir / "models"
            with (
                patch("strategy_lab.multi_market_dataset", return_value=(dataset, realtime, ["Binance", "Bitvavo"])),
                patch("strategy_lab.fit_lightgbm", return_value=DummyLGBM()),
                patch("strategy_lab.model_predict", side_effect=lambda _m, r: [[0.1, 0.7, 0.2] for _ in r]),
            ):
                report1 = strategy_lab.run(
                    models_dir, scope="core", train_all=False, data_dir=data_dir, live_quotes=live_quotes,
                )
                report2 = strategy_lab.run(
                    models_dir, scope="all_markets", train_all=False, data_dir=data_dir, live_quotes=live_quotes[:1],
                )

            ledger_file = models_dir / "training_ledger.jsonl"
            self.assertTrue(ledger_file.is_file())
            lines = [json.loads(line) for line in ledger_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual(len(lines), 2)

            first = lines[0]
            self.assertEqual(first["data_from"], report1["data_from"])
            self.assertEqual(first["data_until"], report1["data_until"])
            self.assertEqual(first["realtime_quotes_count"], 2)
            self.assertIsNotNone(first["realtime_from"])
            self.assertIsNotNone(first["realtime_until"])
            self.assertEqual(first["cleanup"]["remaining"], 0)
            self.assertTrue(first["cleanup"]["verified"])
            self.assertEqual(lines[1]["scope"], "all_markets")
            self.assertEqual(lines[1]["realtime_quotes_count"], 1)

            services = ModelServices(data_dir)
            snap = services.snapshot()
            self.assertEqual(len(snap["history"]["ledger"]), 2)
            # Newest entry first
            self.assertEqual(snap["history"]["ledger"][0]["run_id"], lines[1]["run_id"])
            self.assertEqual(snap["history"]["ledger"][1]["run_id"], lines[0]["run_id"])

            # Verify on_history_complete callback invocation
            callback_reports = []
            services.on_history_complete = callback_reports.append

            class FakeProc:
                returncode = 0
                stdout = io.StringIO('{"type":"progress","phase":"complete","percent":100}\n')
                stdin = None

                def poll(self):
                    return 0

                def wait(self, timeout=None):
                    return 0

            with patch.object(services, "_spawn", return_value=FakeProc()):
                services._history(scope="core", all_models=False)
            self.assertEqual(len(callback_reports), 1)
            self.assertEqual(callback_reports[0]["data_until"], report2["data_until"])

    def test_model_advisor_training_review_and_secret_guard(self):
        cfg = ProviderConfig("https://openrouter.ai/api/v1", "openrouter/free", api_key="sk-secret-trainer-token")
        summary = {"mode": "PAPER_ONLY", "qualified": False, "ledger_runs": 2}

        fenced = (
            "```json\n"
            '{"verdict": "TUNE_FEATURES", "summary": "  Drawdown\\n  zu   hoch.  ", '
            '"actions": ["  DI-Schwelle   prüfen  ", "Kostenpuffer erhöhen", "", '
            '"3", "4", "5", "6", "7"]}\n'
            "```"
        )
        with patch("model_advisor.chat_completion", return_value=fenced):
            review = training_review(cfg, summary)
        self.assertEqual(review["verdict"], "TUNE_FEATURES")
        self.assertEqual(review["summary"], "Drawdown zu hoch.")
        self.assertEqual(review["actions"], ["DI-Schwelle prüfen", "Kostenpuffer erhöhen", "3", "4", "5", "6"])

        # Reject invalid verdicts or malformed JSON
        for bad in (
            '{"verdict":"GO_LIVE","summary":"Ok","actions":[]}',
            '{"verdict":"KEEP_PAPER","summary":"Ok","actions":[],"extra":1}',
            "not-json",
        ):
            with self.subTest(bad=bad), patch("model_advisor.chat_completion", return_value=bad):
                with self.assertRaises(ProviderError):
                    training_review(cfg, summary)

        # Secret non-leakage guard rejects echoed API key (both direct api_key and env-backed key)
        leaked = '{"verdict":"KEEP_PAPER","summary":"Key sk-secret-trainer-token ok","actions":[]}'
        with patch("model_advisor.chat_completion", return_value=leaked):
            with self.assertRaises(ProviderError):
                training_review(cfg, summary)

        env_cfg = ProviderConfig("https://openrouter.ai/api/v1", "openrouter/free", api_key_env="SPREADWERK_TEST_SECRET")
        with (
            patch.dict("os.environ", {"SPREADWERK_TEST_SECRET": "env-secret-value-42"}),
            patch("model_advisor.chat_completion", return_value='{"verdict":"LOWER_RISK","summary":"Ok","actions":["Use env-secret-value-42"]}'),
        ):
            with self.assertRaises(ProviderError):
                training_review(env_cfg, summary)

    def test_extended_causal_features_indices_flat_bars_and_causality(self):
        self.assertEqual(
            FEATURES[:12],
            (
                "return_1", "return_5", "return_20", "ema_gap", "macd", "atr", "rsi",
                "volume_delta", "spread_bps", "book_imbalance", "sentiment", "confidence",
            ),
        )
        self.assertEqual(
            FEATURES[12:],
            (
                "trend_20_60", "close_vs_ema50", "donchian_pos_20", "donchian_pos_60",
                "vol_ratio", "ret_60", "sharpe_20", "drawdown_60",
            ),
        )
        self.assertEqual(len(FEATURES), 20)

        flat_bars = [Bar(i + 1, i + 2, 100.0, 100.0, 100.0, 100.0, 10.0) for i in range(70)]
        flat_ind = Indicators()
        outputs = [flat_ind.add(bar) for bar in flat_bars]
        self.assertTrue(all(item is None for item in outputs[:25]))
        for vec in outputs[25:]:
            self.assertEqual(len(vec), 20)
            # Indices 8..11 are optional orderbook/news inputs (NaN when omitted); 0..7 and 12..19 must be finite.
            self.assertTrue(all(math.isfinite(vec[idx]) for idx in (*range(8), *range(12, 20))))
            self.assertEqual(vec[14], 0.5)
            self.assertEqual(vec[15], 0.5)
            self.assertEqual(vec[16], 1.0)
            self.assertEqual(vec[18], 0.0)
            self.assertEqual(vec[19], 0.0)

        bars = daily_bars(100)
        altered = bars[:50] + [replace(b, open=b.open * 3, high=b.high * 3, low=b.low * 3, close=b.close * 3) for b in bars[50:]]
        orig_ind = Indicators()
        alt_ind = Indicators()
        orig_vecs = [orig_ind.add(b) for b in bars]
        alt_vecs = [alt_ind.add(b) for b in altered]
        self.assertEqual(repr(orig_vecs[:50]), repr(alt_vecs[:50]))
        for vec in orig_vecs[25:]:
            self.assertTrue(0.0 <= vec[14] <= 1.0)
            self.assertTrue(0.0 <= vec[15] <= 1.0)
            self.assertGreater(vec[16], 0.0)
            self.assertLessEqual(vec[19], 0.0)

    def test_apply_hysteresis_min_hold_trend_gate_and_inner_validation_isolation(self):
        # Verify apply_hysteresis enforces trend_gate, min_hold_bars, and DI outlier blocking.
        up_feat = [0.0] * 20
        up_feat[12] = 0.02
        up_feat[13] = 0.03
        down_feat = [0.0] * 20
        down_feat[12] = -0.02
        down_feat[13] = -0.03
        synth_rows = [
            (10, tuple(down_feat), HOLD, 15),  # blocked by trend_gate
            (11, tuple(up_feat), BUY, 16),     # enters BUY
            (12, tuple(up_feat), SELL, 17),    # held: 1 < min_hold_bars=3 -> HOLD
            (13, tuple(up_feat), SELL, 18),    # held: 2 < min_hold_bars=3 -> HOLD
            (14, tuple(up_feat), SELL, 19),    # 3 >= min_hold_bars=3 -> SELL
        ]
        probs = [
            [0.05, 0.10, 0.85],
            [0.05, 0.10, 0.85],
            [0.80, 0.10, 0.10],
            [0.80, 0.10, 0.10],
            [0.80, 0.10, 0.10],
        ]
        signals, di_blocked = strategy_lab.apply_hysteresis(
            synth_rows, probs, (0.55, 0.55, 3, True),
        )
        self.assertEqual(di_blocked, 0)
        self.assertEqual([signals[r[0] + 1] for r in synth_rows], [HOLD, BUY, HOLD, HOLD, SELL])

        # Verify evaluate() uses inner validation strictly inside train with zero test leakage
        # and falls back to DEFAULT_HYSTERESIS when inner predictions fail.
        bars = daily_bars(240)
        seen_batches = []

        class DummyLGBM:
            def model_to_string(self):
                return "dummy-hyst-model"

        def spy_predict(_model, batch):
            seen_batches.append(len(batch))
            return [[0.10, 0.15, 0.75] if idx % 5 == 0 else [0.75, 0.15, 0.10] if idx % 5 == 3 else [0.10, 0.80, 0.10]
                    for idx, _ in enumerate(batch)]

        with TemporaryDirectory() as folder:
            out_dir = Path(folder)
            with (
                patch("strategy_lab.fit_lightgbm", return_value=DummyLGBM()),
                patch("strategy_lab.model_predict", side_effect=spy_predict),
            ):
                report1 = strategy_lab.evaluate(bars, RULES, strategy_lab.PROFILE["crypto_daily"], out_dir, name="BTCEUR")

            # Each of the 3 folds predicts on inner_val first, then test -> 6 calls total.
            self.assertEqual(len(seen_batches), 6)
            for fold in report1["folds"]:
                self.assertIn("hysteresis", fold)

            # Corrupting test-only predictions must not alter the inner-selected hysteresis parameters.
            call_counter = {"n": 0}

            def test_altered_predict(_model, batch):
                call_counter["n"] += 1
                if call_counter["n"] % 2 == 1:
                    return spy_predict(_model, batch)
                return [[0.85, 0.10, 0.05] for _ in batch]

            with (
                patch("strategy_lab.fit_lightgbm", return_value=DummyLGBM()),
                patch("strategy_lab.model_predict", side_effect=test_altered_predict),
            ):
                report2 = strategy_lab.evaluate(bars, RULES, strategy_lab.PROFILE["crypto_daily"], out_dir, name="BTCEUR")

            self.assertEqual(
                [f["hysteresis"] for f in report1["folds"]],
                [f["hysteresis"] for f in report2["folds"]],
            )

            # Fallback to (0.55, 0.55, 3, True) when inner_val prediction fails / mismatches length.
            call_counter["n"] = 0

            def broken_inner_predict(_model, batch):
                call_counter["n"] += 1
                if call_counter["n"] % 2 == 1:
                    return [[0.1, 0.8, 0.1]]  # mismatched length triggers graceful fallback
                return [[0.1, 0.8, 0.1] for _ in batch]

            with (
                patch("strategy_lab.fit_lightgbm", return_value=DummyLGBM()),
                patch("strategy_lab.model_predict", side_effect=broken_inner_predict),
            ):
                fallback_report = strategy_lab.evaluate(bars, RULES, strategy_lab.PROFILE["crypto_daily"], out_dir, name="BTCEUR")
            for fold in fallback_report["folds"]:
                self.assertEqual(
                    fold["hysteresis"],
                    {"buy_thresh": 0.55, "sell_thresh": 0.55, "min_hold_bars": 3, "trend_gate": True},
                )

    def test_run_experiments_risk_alignment_and_full_history_propagation(self):
        bars = daily_bars(240)
        archive_risk = Risk(fee_bps=80, slippage_bps=5)
        recorded = {}

        def fake_lstm(b_arg, rows, train, test, directory, tag, *, rules=None, risk=None):
            recorded["lstm_risk"] = risk
            recorded["lstm_rows_len"] = len(rows)
            recorded["lstm_labels"] = [r[2] for r in rows]
            artifact = f"{tag}.lstm.pt"
            (Path(directory) / artifact).write_bytes(b"lstm")
            return {"engine": "PyTorch LSTM + scikit-learn", "epochs": 3, "artifact": artifact}, {
                row[0] + 1: HOLD for row in test
            }

        def fake_ppo(b_arg, rules, train_rows, test_rows, directory, tag, *, strict_finrl=False, risk=None):
            recorded["ppo_risk"] = risk
            artifact = f"{tag}.ppo.zip"
            (Path(directory) / artifact).write_bytes(b"ppo")
            return {"engine": "Stable-Baselines3 PPO", "training_steps": 8192, "artifact": artifact}, {
                row[0] + 1: HOLD for row in test_rows
            }

        with TemporaryDirectory() as folder:
            out_dir = Path(folder)
            with (
                patch("model_experiments.lstm_fit", side_effect=fake_lstm),
                patch("model_experiments.ppo_fit", side_effect=fake_ppo),
            ):
                exp = model_experiments.run_experiments(
                    bars, RULES, out_dir, market="BTCEUR", algorithm="both", risk=archive_risk,
                )

        self.assertEqual(exp["risk"], {"fee_bps": 80, "slippage_bps": 5, "max_position": 0.5, "close_stop": 0.06, "drawdown_limit": 0.12})
        self.assertEqual(recorded["lstm_risk"], archive_risk)
        self.assertEqual(recorded["ppo_risk"], archive_risk)
        expected_hurdle = 2 * (archive_risk.fee_bps + archive_risk.slippage_bps)
        self.assertEqual(recorded["lstm_labels"], [r[2] for r in causal_examples(bars, 4, expected_hurdle)])

        # Verify strategy_lab.run(scope="full_history", train_all=True) passes archive risk to run_experiments.
        class DummyPlan:
            key = "Binance-BTCEUR"
            venue = "Binance"
            symbol = "BTCEUR"
            start = "2025-01-01"
            end = "2026-01-01"

        class DummyLGBM:
            def model_to_string(self):
                return "dummy-full-hist"

        captured_run_exp = {}

        def spy_run_experiments(*args, **kwargs):
            captured_run_exp["risk"] = kwargs.get("risk")
            return {
                "train": 100, "test": 30, "test_from": "2026-01-01T00:00:00+00:00",
                "test_until": "2026-02-01T00:00:00+00:00",
                "lstm": {"engine": "PyTorch LSTM + scikit-learn", "artifact": "a.lstm.pt"},
                "ppo": {"engine": "Stable-Baselines3 PPO", "artifact": "a.ppo.zip"},
                "baseline": {},
            }

        with TemporaryDirectory() as folder:
            data_dir = Path(folder)
            models_dir = data_dir / "models"
            models_dir.mkdir(parents=True)
            (models_dir / "a.lstm.pt").write_bytes(b"1")
            (models_dir / "a.ppo.zip").write_bytes(b"2")
            with (
                patch("strategy_lab.training_plan", return_value=([DummyPlan()], {"Binance": {}})),
                patch("strategy_lab.training_market", return_value=(bars, RULES, {"venue": "Binance", "symbol": "BTCEUR"})),
                patch("strategy_lab.fit_lightgbm", return_value=DummyLGBM()),
                patch("strategy_lab.model_predict", side_effect=lambda _m, r: [[0.1, 0.8, 0.1] for _ in r]),
                patch("model_experiments.run_experiments", side_effect=spy_run_experiments),
            ):
                for status, reused, trained in (
                    ("complete", False, True), ("complete", True, False), ("unavailable", False, False)
                ):
                    with self.subTest(status=status, reused=reused), patch(
                        "orderbook_lab.run_latest", return_value={
                            "status": status, "reused": reused, "coverage": {"selected_minutes": 1440},
                        },
                    ) as orderbook:
                        report = strategy_lab.run(models_dir, scope="full_history", train_all=True, data_dir=data_dir)
                        orderbook.assert_called_once_with(data_dir, output=models_dir)
                        self.assertEqual(report["status"], "complete")
                        self.assertEqual(report["orderbook"]["status"], status)
                        self.assertEqual(report["orderbook"]["reused"], reused)
                        self.assertEqual("LightGBM Orderbook 1m" in report["models_trained"], trained)
        self.assertEqual(captured_run_exp["risk"], Risk(fee_bps=80, slippage_bps=5))


