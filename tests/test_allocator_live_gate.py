import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from allocator import compute_allocation
from live_gate import CONFIRM_PHRASE, LiveGate


def _quote(venue, symbol, bid, ask, bid_size=2.0, ask_size=2.0, min_quote=5.0, stale=False):
    return {
        "venue": venue,
        "symbol": symbol,
        "pair": f"{symbol}/EUR",
        "bid": bid,
        "ask": ask,
        "bid_size": bid_size,
        "ask_size": ask_size,
        "min_quote": min_quote,
        "stale": stale,
    }


def _cat(venue, symbol, min_quote=5.0, eligible=True):
    return {
        "venue": venue,
        "symbol": symbol,
        "pair": f"{symbol}EUR",
        "min_quote": min_quote,
        "eligible": eligible,
    }


class AllocatorTests(unittest.TestCase):
    def test_budget_reserve_max_coin_share_and_validation(self):
        quotes = [
            _quote("Kraken", "BTC", 100.0, 100.1, bid_size=5.0, ask_size=5.0),
            _quote("Coinbase", "ETH", 50.0, 50.05, bid_size=10.0, ask_size=10.0),
            _quote("Bitvavo", "SOL", 20.0, 20.02, bid_size=20.0, ask_size=20.0),
        ]
        catalog = [
            _cat("Kraken", "BTC", min_quote=5.0),
            _cat("Coinbase", "ETH", min_quote=5.0),
            _cat("Bitvavo", "SOL", min_quote=5.0),
        ]
        result = compute_allocation(
            25.0,
            quotes,
            catalog,
            max_coin_share=0.40,
            reserve_share=0.20,
        )
        self.assertEqual(result["budget_eur"], 25.0)
        self.assertEqual(result["reserve_eur"], 5.0)
        self.assertEqual(result["deployable_eur"], 20.0)
        self.assertEqual(result["allocated_eur"], 20.0)
        self.assertEqual(result["unallocated_eur"], 0.0)
        self.assertEqual(result["eligible_count"], 3)
        self.assertEqual(len(result["allocations"]), 3)
        for item in result["allocations"]:
            self.assertLessEqual(item["eur"], 10.0)
            self.assertGreaterEqual(item["eur"], item["min_quote_eur"])
            self.assertLessEqual(item["share_pct"], 40.0)

        # Validation rejects booleans, NaN, and out-of-range parameters
        for kwargs in (
            {"budget_eur": 5.0},
            {"budget_eur": True},
            {"budget_eur": float("nan")},
            {"budget_eur": 25.0, "reserve_share": 0.95},
            {"budget_eur": 25.0, "max_coin_share": 0.05},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                compute_allocation(quotes=quotes, catalog=catalog, **kwargs)

    def test_min_quote_stale_and_ineligible_filtering(self):
        quotes = [
            _quote("Binance", "BTC", 100.0, 100.1, bid_size=5.0, ask_size=5.0),
            _quote("Kraken", "ETH", 50.0, 50.05, bid_size=5.0, ask_size=5.0),
            _quote("Coinbase", "SOL", 20.0, 20.02, bid_size=5.0, ask_size=5.0, stale=True),
            _quote("Bitvavo", "XRP", 1.0, 1.001, bid_size=500.0, ask_size=500.0),
            _quote("Bitstamp", "ADA", 0.5, 0.501, bid_size=500.0, ask_size=500.0),
        ]
        catalog = [
            _cat("Binance", "BTC", min_quote=5.0, eligible=True),
            _cat("Kraken", "ETH", min_quote=25.0, eligible=True),   # > deployable (20 EUR)
            _cat("Coinbase", "SOL", min_quote=5.0, eligible=True),  # stale quote
            _cat("Bitvavo", "XRP", min_quote=5.0, eligible=False),  # ineligible in catalog
            _cat("Bitstamp", "ADA", min_quote=12.0, eligible=True), # > max_coin_share (10 EUR)
        ]
        result = compute_allocation(25.0, quotes, catalog, max_coin_share=0.40, reserve_share=0.20)
        # Only BTC fits deployable_eur=20 and max_coin=10
        self.assertEqual(result["eligible_count"], 2)  # BTC and ADA passed deployable filter
        self.assertEqual([a["symbol"] for a in result["allocations"]], ["BTC"])
        self.assertEqual(result["allocations"][0]["eur"], 10.0)
        self.assertEqual(result["allocated_eur"], 10.0)
        self.assertEqual(result["unallocated_eur"], 10.0)

    def test_spread_depth_scoring_picks_best_venue_and_weights(self):
        quotes = [
            # BTC on Binance has much tighter spread and deeper book than Kraken
            _quote("Binance", "BTC", 100.0, 100.05, bid_size=10.0, ask_size=10.0),
            _quote("Kraken", "BTC", 100.0, 101.0, bid_size=0.2, ask_size=0.2),
            # ETH has wide spread and shallow depth compared to BTC
            _quote("Coinbase", "ETH", 50.0, 50.60, bid_size=0.3, ask_size=0.3),
        ]
        catalog = [
            _cat("Binance", "BTC", min_quote=5.0),
            _cat("Kraken", "BTC", min_quote=5.0),
            _cat("Coinbase", "ETH", min_quote=5.0),
        ]
        result = compute_allocation(
            25.0, quotes, catalog, max_coin_share=0.60, reserve_share=0.20,
        )
        by_sym = {item["symbol"]: item for item in result["allocations"]}
        self.assertEqual(by_sym["BTC"]["venue"], "Binance")
        self.assertGreater(by_sym["BTC"]["score"], by_sym["ETH"]["score"])
        self.assertGreater(by_sym["BTC"]["eur"], by_sym["ETH"]["eur"])

    def test_inventory_skew_penalizes_overweight_and_boosts_underweight(self):
        # Symmetric quotes so scoring differences come strictly from inventory skew
        quotes = [
            _quote("Binance", "BTC", 100.0, 100.1, bid_size=4.0, ask_size=4.0),
            _quote("Binance", "ETH", 100.0, 100.1, bid_size=4.0, ask_size=4.0),
        ]
        catalog = [_cat("Binance", "BTC", 5.0), _cat("Binance", "ETH", 5.0)]

        baseline = compute_allocation(40.0, quotes, catalog, max_coin_share=0.70, reserve_share=0.20)
        base_by_sym = {item["symbol"]: item for item in baseline["allocations"]}
        self.assertEqual(base_by_sym["BTC"]["score"], base_by_sym["ETH"]["score"])

        # Heavy existing BTC balance (0.5 BTC = ~50 EUR) should penalize BTC and boost ETH
        skewed = compute_allocation(
            40.0,
            quotes,
            catalog,
            max_coin_share=0.70,
            reserve_share=0.20,
            current_balances=[{"venue": "Binance", "assets": {"BTC": 0.5, "ETH": 0.0}}],
        )
        skew_by_sym = {item["symbol"]: item for item in skewed["allocations"]}
        self.assertGreater(skew_by_sym["ETH"]["score"], skew_by_sym["BTC"]["score"])
        self.assertGreater(skew_by_sym["ETH"]["eur"], skew_by_sym["BTC"]["eur"])
        self.assertIn("Bestand übergewichtet", skew_by_sym["BTC"]["reason"])
        self.assertIn("Bestand untergewichtet", skew_by_sym["ETH"]["reason"])

    def test_ml_qualification_bonus_and_qualification_target_bonus(self):
        quotes = [
            _quote("Binance", "BTC", 100.0, 100.1, bid_size=4.0, ask_size=4.0),
            _quote("Bitvavo", "ETH", 100.0, 100.1, bid_size=4.0, ask_size=4.0),
        ]
        catalog = [_cat("Binance", "BTC", 5.0), _cat("Bitvavo", "ETH", 5.0)]
        strategy_report = {
            "markets": [
                {"symbol": "ETH/EUR", "qualified": True},
                {"symbol": "BTCEUR", "qualified": False},
            ]
        }
        qualification = {
            "advantage_eur": 0.45,
            "stats": {"closed_cycles": 3, "closed_cycle_net_eur": 0.30},
            "plan": {"symbol": "BTC", "buy": "Binance", "seed_venue": "Bitvavo"},
        }
        result = compute_allocation(
            40.0,
            quotes,
            catalog,
            strategy_report=strategy_report,
            qualification=qualification,
            max_coin_share=0.70,
            reserve_share=0.20,
        )
        by_sym = {item["symbol"]: item for item in result["allocations"]}
        self.assertTrue(by_sym["ETH"]["ml_qualified"])
        self.assertFalse(by_sym["BTC"]["ml_qualified"])
        # ETH gets +25 ML bonus, BTC gets +5 qualification bonus => ETH is 20 points higher
        self.assertAlmostEqual(by_sym["ETH"]["score"] - by_sym["BTC"]["score"], 20.0, places=2)
        self.assertIn("ML-qualifiziert", by_sym["ETH"]["reason"])

    def test_stablecoins_are_excluded_from_allocations(self):
        quotes = [
            _quote("Binance", "BTC", 100.0, 100.1, bid_size=5.0, ask_size=5.0),
            _quote("Binance", "USDT", 0.92, 0.9201, bid_size=5000.0, ask_size=5000.0),
            _quote("Kraken", "USDC", 0.92, 0.9201, bid_size=5000.0, ask_size=5000.0),
            _quote("Bitvavo", "EURC", 1.0, 1.0001, bid_size=5000.0, ask_size=5000.0),
            _quote("Coinbase", "DAI", 0.92, 0.9202, bid_size=5000.0, ask_size=5000.0),
            _quote("Binance", "FDUSD", 0.92, 0.9202, bid_size=5000.0, ask_size=5000.0),
            _quote("Binance", "TUSD", 0.92, 0.9202, bid_size=5000.0, ask_size=5000.0),
            _quote("Kraken", "PYUSD", 0.92, 0.9202, bid_size=5000.0, ask_size=5000.0),
        ]
        catalog = [_cat(q["venue"], q["symbol"], min_quote=5.0) for q in quotes]
        result = compute_allocation(
            25.0, quotes, catalog, max_coin_share=0.40, reserve_share=0.20,
        )
        self.assertEqual(result["eligible_count"], 1)
        self.assertEqual([a["symbol"] for a in result["allocations"]], ["BTC"])

    def test_champion_bonus_and_reason_preserve_default_scoring(self):
        quotes = [
            _quote("Binance", "BTC", 100.0, 100.1, bid_size=4.0, ask_size=4.0),
            _quote("Bitvavo", "ETH", 100.0, 100.1, bid_size=4.0, ask_size=4.0),
        ]
        catalog = [_cat("Binance", "BTC", 5.0), _cat("Bitvavo", "ETH", 5.0)]
        baseline = compute_allocation(40.0, quotes, catalog, max_coin_share=0.70, reserve_share=0.20)
        explicit_none = compute_allocation(
            40.0, quotes, catalog, champions=None, max_coin_share=0.70, reserve_share=0.20,
        )
        self.assertEqual(baseline, explicit_none)

        champions_summary = {
            "champions": 1,
            "best": {"symbol": "ETH", "qualified": True, "score_eur": 29.0},
            "markets": {
                "ETH": {"symbol": "ETH", "qualified": True, "score_eur": 29.0},
                "BTC": {"symbol": "BTCEUR", "qualified": False, "score_eur": 24.0},
            },
        }
        boosted = compute_allocation(
            40.0, quotes, catalog, champions=champions_summary, max_coin_share=0.70, reserve_share=0.20,
        )
        by_sym = {item["symbol"]: item for item in boosted["allocations"]}
        self.assertTrue(by_sym["ETH"]["champion"])
        self.assertFalse(by_sym["BTC"]["champion"])
        self.assertAlmostEqual(by_sym["ETH"]["score"] - by_sym["BTC"]["score"], 20.0, places=2)
        self.assertIn("Champion", by_sym["ETH"]["reason"])
        self.assertNotIn("Champion", by_sym["BTC"]["reason"])


class LiveGateTests(unittest.TestCase):
    @staticmethod
    def _passing_snapshots():
        strategy = {
            "history": {
                "ledger": [
                    {"run_id": f"run-{i}", "cleanup": {"verified": True, "remaining": 0}}
                    for i in range(3)
                ],
                "report": {"qualified": True},
            }
        }
        qualification = {
            "advantage_eur": 0.50,
            "stats": {"closed_cycles": 5, "closed_cycle_net_eur": 0.40},
        }
        account = {"max_drawdown_pct": 2.4}
        return strategy, qualification, account

    def test_all_five_gates_evaluation_and_unlock_preserves_paper_only(self):
        with TemporaryDirectory() as folder:
            gate = LiveGate(Path(folder))
            strategy, qualification, account = self._passing_snapshots()

            initial = gate.evaluate(strategy, qualification, account)
            self.assertEqual(initial["mode"], "PAPER_ONLY")
            self.assertTrue(initial["live_ready"])
            self.assertFalse(initial["armed"])
            gates_by_id = {item["id"]: item for item in initial["gates"]}
            self.assertEqual(
                set(gates_by_id.keys()),
                {
                    "min_training_runs",
                    "walk_forward_qualified",
                    "forward_paper_cycles",
                    "drawdown_within_limit",
                    "manual_unlock_and_limits",
                },
            )
            self.assertTrue(gates_by_id["min_training_runs"]["passed"])
            self.assertTrue(gates_by_id["walk_forward_qualified"]["passed"])
            self.assertTrue(gates_by_id["forward_paper_cycles"]["passed"])
            self.assertTrue(gates_by_id["drawdown_within_limit"]["passed"])
            self.assertFalse(gates_by_id["manual_unlock_and_limits"]["passed"])

            # Exact confirmation unlocks Gate 5 while preserving PAPER_ONLY invariant
            status, unlocked = gate.set_armed(True, CONFIRM_PHRASE, strategy, qualification, account)
            self.assertEqual(status, 200)
            self.assertEqual(unlocked["mode"], "PAPER_ONLY")
            self.assertTrue(unlocked["live_ready"])
            self.assertTrue(unlocked["armed"])
            self.assertTrue(all(item["passed"] for item in unlocked["gates"]))

            # Persists across reload and still stays PAPER_ONLY
            reloaded = LiveGate(Path(folder))
            snap = reloaded.evaluate(strategy, qualification, account)
            self.assertEqual(snap["mode"], "PAPER_ONLY")
            self.assertTrue(snap["armed"])

    def test_409_refusal_when_paper_gates_unmet_or_confirmation_wrong(self):
        with TemporaryDirectory() as folder:
            gate = LiveGate(Path(folder))
            strategy, qualification, account = self._passing_snapshots()

            # 1. Wrong confirmation phrase -> 409
            status, body = gate.set_armed(True, "WRONG-PHRASE", strategy, qualification, account)
            self.assertEqual(status, 409)
            self.assertEqual(body["live_gate"]["mode"], "PAPER_ONLY")
            self.assertFalse(body["live_gate"]["armed"])

            # 2. Fewer than 3 verified runs -> 409 even with exact confirm
            bad_runs = {
                "history": {
                    "ledger": [{"cleanup": {"verified": True}}, {"cleanup": {"verified": False}}],
                    "report": {"qualified": True},
                }
            }
            status, body = gate.set_armed(True, CONFIRM_PHRASE, bad_runs, qualification, account)
            self.assertEqual(status, 409)
            self.assertFalse(body["live_gate"]["live_ready"])

            # 3. Walk-forward not qualified -> 409
            bad_wf = {
                "history": {
                    "ledger": strategy["history"]["ledger"],
                    "report": {"qualified": False},
                }
            }
            status, body = gate.set_armed(True, CONFIRM_PHRASE, bad_wf, qualification, account)
            self.assertEqual(status, 409)
            self.assertFalse(body["live_gate"]["live_ready"])

            # 4. Forward paper cycles unmet (<5 or non-positive net/advantage) -> 409
            bad_qual = {"advantage_eur": 0.10, "stats": {"closed_cycles": 4, "closed_cycle_net_eur": 0.2}}
            status, body = gate.set_armed(True, CONFIRM_PHRASE, strategy, bad_qual, account)
            self.assertEqual(status, 409)
            self.assertFalse(body["live_gate"]["live_ready"])

            # 5. Drawdown >= 5.0% -> 409
            bad_acc = {"max_drawdown_pct": 5.0}
            status, body = gate.set_armed(True, CONFIRM_PHRASE, strategy, qualification, bad_acc)
            self.assertEqual(status, 409)
            self.assertFalse(body["live_gate"]["live_ready"])
            self.assertEqual(body["live_gate"]["mode"], "PAPER_ONLY")

    def test_kill_switch_disarm_and_tripped_lock(self):
        with TemporaryDirectory() as folder:
            gate = LiveGate(Path(folder))
            strategy, qualification, account = self._passing_snapshots()
            status, unlocked = gate.set_armed(True, CONFIRM_PHRASE, strategy, qualification, account)
            self.assertEqual(status, 200)
            self.assertTrue(unlocked["armed"])

            # Kill-Switch disarm
            status, disarmed = gate.set_armed(False, "", strategy, qualification, account)
            self.assertEqual(status, 200)
            self.assertEqual(disarmed["mode"], "PAPER_ONLY")
            self.assertFalse(disarmed["armed"])
            self.assertFalse(LiveGate(Path(folder)).evaluate(strategy, qualification, account)["armed"])

            # Persisted kill_switch_tripped prevents re-arming with 409
            saved = json.loads((Path(folder) / "live_gate.json").read_text(encoding="utf-8"))
            saved["kill_switch_tripped"] = True
            (Path(folder) / "live_gate.json").write_text(json.dumps(saved), encoding="utf-8")
            tripped_gate = LiveGate(Path(folder))
            status, refused = tripped_gate.set_armed(True, CONFIRM_PHRASE, strategy, qualification, account)
            self.assertEqual(status, 409)
            self.assertFalse(refused["live_gate"]["armed"])
            self.assertEqual(refused["live_gate"]["mode"], "PAPER_ONLY")

    def test_update_config_validation_and_persistence(self):
        with TemporaryDirectory() as folder:
            gate = LiveGate(Path(folder))
            updated = gate.update_config({
                "budget_eur": 50,
                "max_coin_share": 0.35,
                "reserve_share": 0.25,
                "max_daily_loss_eur": 8.5,
            })
            self.assertEqual(updated["budget_eur"], 50.0)
            self.assertEqual(updated["max_coin_share"], 0.35)
            self.assertEqual(updated["reserve_share"], 0.25)
            self.assertEqual(updated["max_daily_loss_eur"], 8.5)
            self.assertEqual(LiveGate(Path(folder)).config["budget_eur"], 50.0)

            with self.assertRaises(ValueError):
                gate.update_config({"unknown_field": 1})
            with self.assertRaises(ValueError):
                gate.update_config({"budget_eur": 5})


if __name__ == "__main__":
    unittest.main()
