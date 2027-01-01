import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

from historical_backtest import (
    build_signals,
    calculate_buy_and_hold_benchmark,
    normalize_candles,
    run_historical_replay,
    run_multi_market_replay,
    run_shared_capital_multi_market_replay,
    run_walk_forward_replay,
    run_trend_filter_walk_forward,
    run_repeated_shared_capital_walk_forward,
    format_multi_market_report,
    TURNOVER_LOOKBACK,
)


def make_candles(count=290):
    rows = []
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for index in range(count):
        rows.append({
            "timestamp": (start + timedelta(minutes=5 * index)).isoformat(),
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 10.0,
            "turnover": 5_000_000.0,
        })
    # A high-volume bullish close with a strong close location and 24h rise.
    rows[TURNOVER_LOOKBACK].update({
        "open": 101.0,
        "high": 102.0,
        "low": 100.0,
        "close": 102.0,
        "volume": 30.0,
    })
    return rows


class HistoricalBacktestTests(unittest.TestCase):
    def test_historical_download_rejects_more_than_fifty_thousand_candles(self):
        from historical_backtest import fetch_historical_candles
        with self.assertRaises(ValueError):
            fetch_historical_candles("KRW-BTC", 50001)

    def test_historical_download_retries_rate_limit_before_returning_data(self):
        from historical_backtest import fetch_historical_candles

        class FakeResponse:
            def __init__(self, status_code, rows):
                self.status_code = status_code
                self.headers = {"Retry-After": "0"}
                self._rows = rows

            def raise_for_status(self):
                if self.status_code >= 400:
                    import requests
                    raise requests.HTTPError(f"HTTP {self.status_code}")

            def json(self):
                return self._rows

        class FakeSession:
            def __init__(self):
                self.headers = {}
                self.calls = 0

            def get(self, *args, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    return FakeResponse(429, [])
                row = {
                    "candle_date_time_utc": "2026-01-01T00:00:00",
                    "opening_price": 100,
                    "high_price": 101,
                    "low_price": 99,
                    "trade_price": 100,
                    "candle_acc_trade_volume": 10,
                    "candle_acc_trade_price": 1000,
                }
                return FakeResponse(200, [row])

        session = FakeSession()
        with patch("historical_backtest.time.sleep"):
            rows = fetch_historical_candles("KRW-BTC", 1, session=session, sleep_seconds=0)
        self.assertEqual(session.calls, 2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["close"], 100.0)

    def test_signal_uses_only_prior_volume_and_rolling_turnover(self):
        rows = make_candles()
        signals, details = build_signals(rows)
        self.assertEqual([i for i, active in enumerate(signals) if active], [TURNOVER_LOOKBACK])
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0]["category"], "강한 매집 후보")
        self.assertGreaterEqual(details[0]["pattern_score"], 60)
        self.assertGreaterEqual(details[0]["entry_score"], 80)

    def test_24h_features_use_the_documented_288_bar_window(self):
        rows = make_candles()
        rows[0]["turnover"] = 999_000_000_000  # outside the turnover sum
        rows[1]["turnover"] += 1234            # first included turnover bar
        signals, details = build_signals(rows)
        self.assertTrue(signals[TURNOVER_LOOKBACK])
        self.assertAlmostEqual(
            details[0]["turnover_24h_krw"],
            288 * 5_000_000 + 1234,
            places=2,
        )
        self.assertAlmostEqual(details[0]["change_24h_pct"], 2.0, places=6)

    def test_future_candle_mutations_cannot_change_an_earlier_signal(self):
        rows = make_candles(350)
        _, original_details = build_signals(rows)
        future_changed = [dict(row) for row in rows]
        for row in future_changed[TURNOVER_LOOKBACK + 1:]:
            row["open"] = 200.0
            row["high"] = 250.0
            row["low"] = 190.0
            row["close"] = 240.0
            row["volume"] = 1_000_000.0
            row["turnover"] = 9_000_000_000.0
        _, changed_details = build_signals(future_changed)
        original_at_signal = next(
            item for item in original_details if item["index"] == TURNOVER_LOOKBACK
        )
        changed_at_signal = next(
            item for item in changed_details if item["index"] == TURNOVER_LOOKBACK
        )
        self.assertEqual(original_at_signal, changed_at_signal)

    def test_positive_momentum_filter_removes_negative_24h_signals(self):
        rows = make_candles()
        rows[0].update({"open": 104.0, "high": 105.0, "low": 99.0, "close": 104.0})
        signals, details = build_signals(rows, min_change_pct=0.0)
        self.assertFalse(any(signals))
        self.assertEqual(details, [])

    def test_btc_regime_filter_uses_aligned_completed_btc_candles(self):
        rows = make_candles()
        btc = make_candles()
        allowed, _ = build_signals(rows, btc_candles=btc, min_btc_change_pct=1.0)
        blocked, details = build_signals(rows, btc_candles=btc, min_btc_change_pct=3.0)
        self.assertTrue(allowed[TURNOVER_LOOKBACK])
        self.assertFalse(any(blocked))
        self.assertEqual(details, [])

    def test_short_and_medium_momentum_filters_use_completed_candles(self):
        rows = make_candles(350)
        # A strong volume candle with flat prior 1h/4h momentum remains eligible.
        allowed, _ = build_signals(rows, min_1h_change_pct=0.0, min_4h_change_pct=0.0)
        self.assertTrue(allowed[TURNOVER_LOOKBACK])
        # Make the close before the 1h window materially higher: the signal is blocked.
        rows[TURNOVER_LOOKBACK - 12]["close"] = 110.0
        blocked, details = build_signals(rows, min_1h_change_pct=0.0)
        self.assertFalse(blocked[TURNOVER_LOOKBACK])
        self.assertEqual(details, [])

    def test_trend_filter_walk_forward_reports_later_segment_and_rejects_weak_evidence(self):
        btc = make_candles(600)
        eth = make_candles(600)
        configs = [
            {"name": "base", "min_1h_change_pct": None, "min_4h_change_pct": None},
            {"name": "strict", "min_1h_change_pct": 0.5, "min_4h_change_pct": 1.0},
        ]
        result = run_trend_filter_walk_forward({"KRW-BTC": btc, "KRW-ETH": eth}, configs)
        self.assertEqual(set(result["configurations"]), {"base", "strict"})
        for item in result["configurations"].values():
            self.assertIn("average_test_return_pct", item)
            self.assertIn("research_gate", item)
            self.assertFalse(item["research_gate"]["passed"])
            for market in ("KRW-BTC", "KRW-ETH"):
                self.assertGreaterEqual(
                    item["markets"][market]["first_candle"],
                    btc[int(len(btc) * 0.7)]["timestamp"]
                )

    def test_repeated_shared_capital_walk_forward_rejects_non_finite_or_boolean_fractions(self):
        candles = {"KRW-BTC": make_candles(1000), "KRW-ETH": make_candles(1000)}
        invalid_values = (float("nan"), float("inf"), True, False)
        for value in invalid_values:
            with self.subTest(initial_train_fraction=value):
                with self.assertRaisesRegex(ValueError, "fractions"):
                    run_repeated_shared_capital_walk_forward(
                        candles, initial_train_fraction=value
                    )
            with self.subTest(test_fraction=value):
                with self.assertRaisesRegex(ValueError, "fractions"):
                    run_repeated_shared_capital_walk_forward(
                        candles, test_fraction=value
                    )

    def test_repeated_shared_capital_walk_forward_uses_sequential_untouched_folds(self):
        btc = make_candles(1000)
        eth = make_candles(1000)
        configs = [
            {"name": "base", "min_1h_change_pct": None, "min_4h_change_pct": None},
            {"name": "strict", "min_1h_change_pct": 0.5, "min_4h_change_pct": 1.0},
        ]
        result = run_repeated_shared_capital_walk_forward(
            {"KRW-BTC": btc, "KRW-ETH": eth},
            configurations=configs,
            initial_train_fraction=0.4,
            test_fraction=0.2,
            fold_count=3,
        )
        self.assertEqual(result["fold_count"], 3)
        self.assertEqual(set(result["configurations"]), {"base", "strict"})
        for item in result["configurations"].values():
            self.assertEqual(len(item["folds"]), 3)
            for index, fold in enumerate(item["folds"]):
                self.assertEqual(fold["test_candle_count"], 200)
                self.assertLess(fold["train_last_candle"], fold["test_first_candle"])
                self.assertEqual(
                    set(fold["buy_and_hold_return_by_market_pct"]),
                    {"KRW-BTC", "KRW-ETH"},
                )
                expected_benchmark = sum(
                    fold["buy_and_hold_return_by_market_pct"].values()
                ) / 2
                self.assertAlmostEqual(
                    fold["equal_weight_buy_and_hold_return_pct"], expected_benchmark
                )
                self.assertAlmostEqual(
                    fold["excess_return_vs_equal_weight_buy_and_hold_pct"],
                    fold["return_pct"] - expected_benchmark,
                )
                if index:
                    self.assertLess(
                        item["folds"][index - 1]["test_last_candle"],
                        fold["test_first_candle"],
                    )
            self.assertIn("research_gate", item)
            self.assertFalse(item["research_gate"]["passed"])

    def test_repeated_shared_capital_walk_forward_rejects_overlapping_schedule(self):
        with self.assertRaisesRegex(ValueError, "exceed available history"):
            run_repeated_shared_capital_walk_forward(
                {"KRW-BTC": make_candles(700), "KRW-ETH": make_candles(700)},
                initial_train_fraction=0.5,
                test_fraction=0.3,
                fold_count=2,
            )

    def test_btc_regime_filter_requires_btc_history(self):
        with self.assertRaisesRegex(ValueError, "BTC candles are required"):
            build_signals(make_candles(), min_btc_change_pct=0.0)

    def test_signal_builder_rejects_out_of_order_candles(self):
        rows = make_candles()
        rows[10], rows[11] = rows[11], rows[10]
        with self.assertRaisesRegex(ValueError, "strictly increasing"):
            build_signals(rows)

    def test_signal_builder_rejects_duplicate_timestamps(self):
        rows = make_candles()
        rows[11]["timestamp"] = rows[10]["timestamp"]
        with self.assertRaisesRegex(ValueError, "strictly increasing"):
            build_signals(rows)
    def test_low_24h_turnover_does_not_create_signal(self):
        rows = make_candles()
        for row in rows:
            row["turnover"] = 1_000.0
        signals, details = build_signals(rows)
        self.assertFalse(any(signals))
        self.assertEqual(details, [])

    def test_buy_and_hold_benchmark_applies_entry_and_exit_costs(self):
        rows = make_candles(290)
        result = calculate_buy_and_hold_benchmark(rows, 1_000_000, fee_rate=0.0005, slippage_rate=0.001)
        self.assertLess(result["final_equity"], 1_000_000)
        self.assertAlmostEqual(result["return_pct"], (result["final_equity"] / 1_000_000 - 1) * 100)
        self.assertTrue(result["fully_invested"])

    def test_buy_and_hold_benchmark_reflects_price_change_after_costs(self):
        rows = make_candles(290)
        rows[-1]["close"] = 110.0
        result = calculate_buy_and_hold_benchmark(rows, 1_000_000, fee_rate=0, slippage_rate=0)
        self.assertAlmostEqual(result["final_equity"], 1_100_000)
        self.assertAlmostEqual(result["return_pct"], 10.0)

    def test_buy_and_hold_benchmark_rejects_invalid_inputs(self):
        with self.assertRaises(ValueError):
            calculate_buy_and_hold_benchmark([], 1_000_000)
        with self.assertRaises(ValueError):
            calculate_buy_and_hold_benchmark(make_candles(), 0)
    def test_historical_replay_uses_shared_costed_staged_exit_engine(self):
        rows = make_candles()
        result = run_historical_replay(rows)
        self.assertEqual(result["signal_count"], 1)
        self.assertEqual(result["closed_trade_count"], 0)
        self.assertTrue(result["open_position"])
        self.assertEqual(result["exit_leg_count"], 0)
        self.assertIn("BTC 24시간 수익률 프록시 필터", " ".join(result["assumptions"]))

    def test_higher_transaction_costs_reduce_replay_equity(self):
        rows = make_candles()
        baseline = run_historical_replay(rows, fee_rate=0.0005, slippage_rate=0.001)
        stressed = run_historical_replay(rows, fee_rate=0.0015, slippage_rate=0.003)
        self.assertLess(stressed["final_equity"], baseline["final_equity"])
        self.assertEqual(stressed["fee_rate"], 0.0015)
        self.assertEqual(stressed["slippage_rate"], 0.003)
    def test_normalize_candles_sorts_deduplicates_and_rejects_bad_ohlc(self):
        base = {
            "opening_price": 100,
            "high_price": 102,
            "low_price": 99,
            "trade_price": 101,
            "candle_acc_trade_volume": 10,
            "candle_acc_trade_price": 1000,
        }
        newer = dict(base, candle_date_time_utc="2026-01-01T00:05:00")
        older = dict(base, candle_date_time_utc="2026-01-01T00:00:00")
        duplicate = dict(base, candle_date_time_utc="2026-01-01T00:00:00", trade_price=101.5)
        invalid = dict(base, candle_date_time_utc="2026-01-01T00:10:00", high_price=90)
        result = normalize_candles([newer, older, duplicate, invalid, None])
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["close"], 101.5)
        self.assertLess(result[0]["timestamp"], result[1]["timestamp"])


    def test_multi_market_replay_uses_identical_independent_starting_cash(self):
        btc = make_candles(290)
        eth = make_candles(290)
        eth[-1]["close"] = 105.0
        eth[-1]["high"] = 106.0
        result = run_multi_market_replay(
            {"KRW-BTC": btc, "KRW-ETH": eth}, starting_cash=500_000
        )
        self.assertEqual(result["market_count"], 2)
        self.assertEqual(result["starting_cash_per_market"], 500_000)
        self.assertEqual(result["markets"]["KRW-BTC"]["starting_cash"], 500_000)
        self.assertEqual(result["markets"]["KRW-ETH"]["starting_cash"], 500_000)
        expected = sum(x["return_pct"] for x in result["markets"].values()) / 2
        self.assertAlmostEqual(result["equal_weight_average_return_pct"], expected)
        self.assertIn("독립 가상계정", result["capital_model"])
        report = format_multi_market_report(result)
        self.assertIn("해석 주의", report)
        self.assertIn("\n[KRW-BTC]", report)
        self.assertNotIn("\\n[KRW-BTC]", report)

    def test_shared_capital_replay_aligns_markets_and_uses_one_cash_pool(self):
        btc = make_candles(300)
        eth = make_candles(300)
        eth.pop(10)  # one missing market bar must be excluded from the synchronized replay
        result = run_shared_capital_multi_market_replay(
            {"KRW-BTC": btc, "KRW-ETH": eth},
            starting_cash=1_000_000, fee_rate=0, slippage_rate=0,
        )
        self.assertEqual(result["market_count"], 2)
        self.assertEqual(result["synchronized_candle_count"], 299)
        self.assertIn("shared cash pool", result["capital_model"])
        self.assertIn("KRW-BTC", result["signal_counts"])
        self.assertIn("KRW-ETH", result["signal_counts"])
        self.assertEqual(
            set(result["position_sizing_sensitivity"]["configurations"]),
            {"0.05", "0.10", "0.15", "0.20", "0.25"},
        )
        self.assertEqual(
            result["position_sizing_sensitivity"]["purpose"],
            "in-sample risk-sizing diagnostic only; not a strategy optimization or deployment signal",
        )
        holdout = result["position_sizing_walk_forward"]
        self.assertEqual(holdout["test_candle_count"], 299 - int(299 * 0.70))
        self.assertLess(holdout["train_last_candle"], holdout["test_first_candle"])
        self.assertEqual(
            set(holdout["configurations"]),
            {"0.05", "0.10", "0.15", "0.20", "0.25"},
        )
        self.assertIn("holdout", holdout["purpose"])
        for item in holdout["configurations"].values():
            self.assertIn("return_pct", item)
            self.assertIn("max_drawdown_pct", item)
            self.assertIn("market_attribution", item)
        trend_holdout = result["shared_capital_trend_filter_walk_forward"]
        self.assertEqual(
            set(trend_holdout["configurations"]),
            {"baseline", "1h_0.2_4h_0.5", "1h_0.5_4h_1.0", "1h_1.0_4h_2.0"},
        )
        self.assertEqual(trend_holdout["test_candle_count"], 299 - int(299 * 0.70))
        self.assertIn("untouched", trend_holdout["purpose"])
        for item in trend_holdout["configurations"].values():
            self.assertIn("return_pct", item)
            self.assertIn("profit_factor", item)
            self.assertIn("signal_counts", item)

    def test_walk_forward_reports_train_and_later_test_segments(self):
        btc = make_candles(600)
        eth = make_candles(600)
        result = run_walk_forward_replay({"KRW-BTC": btc, "KRW-ETH": eth})
        self.assertEqual(set(result["thresholds"]), {"-2.0", "0.0", "1.0", "2.0"})
        self.assertIn("research_gate_policy", result)
        for item in result["thresholds"].values():
            self.assertIn("average_train_return_pct", item)
            self.assertIn("average_test_return_pct", item)
            self.assertFalse(item["research_gate"]["passed"])
            self.assertEqual(
                item["research_gate"]["decision"],
                "REJECT_INSUFFICIENT_OR_UNPROFITABLE_EVIDENCE"
            )
            for market in ("KRW-BTC", "KRW-ETH"):
                self.assertLess(
                    item["markets"][market]["train"]["last_candle"],
                    item["markets"][market]["test"]["first_candle"]
                )

    def test_multi_market_replay_rejects_empty_or_invalid_market_input(self):
        with self.assertRaises(ValueError):
            run_multi_market_replay({})
        with self.assertRaises(ValueError):
            run_multi_market_replay({"BTC": make_candles(290)})


if __name__ == "__main__":
    unittest.main()
