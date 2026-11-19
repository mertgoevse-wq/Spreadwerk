import importlib.util
import json
import math
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import model_data
import strategy_lab
from model_features import BUY, HOLD, LABELS, Bar, Sentiment, SentimentCursor, causal_examples
from model_live import LiveFeatures
from model_portfolio import Portfolio, Risk
from model_services import ModelServices, validate_finbert_corpus
from providers import ProviderConfig, chat_completion, fetch_models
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
        live = LiveFeatures()
        inputs = {"bid": 100, "ask": 101, "bid_size": 2, "ask_size": 3}
        for second in range(100, 135):
            live.observe({**inputs, "second": second, "source_ts": second})
        self.assertFalse(live.examples)
        live.observe({**inputs, "second": 136, "source_ts": 136})
        self.assertFalse(live.examples)
        for second in range(137, 181):
            live.observe({**inputs, "second": second, "source_ts": second})
        self.assertGreater(live.labeled, 0)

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

        def fake_lstm(_bars, _rows, _train, test, directory, tag):
            artifact = f"{tag}.lstm.pt"
            (Path(directory) / artifact).write_bytes(b"lstm")
            actions = {row[0] + 1: BUY if idx % 2 == 0 else HOLD for idx, row in enumerate(test)}
            return {"engine": "PyTorch LSTM + scikit-learn", "epochs": 5, "artifact": artifact}, actions

        def fake_ppo(_bars, _rules, _train_rows, test_rows, directory, tag, *, strict_finrl=False):
            artifact = f"{tag}.ppo.zip"
            (Path(directory) / artifact).write_bytes(b"ppo")
            actions = {row[0] + 1: BUY if idx % 4 == 0 else HOLD for idx, row in enumerate(test_rows)}
            return {"engine": "FinRL DRLAgent · Stable-Baselines3 PPO", "training_steps": 4096, "artifact": artifact}, actions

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
