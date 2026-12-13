import unittest
from datetime import datetime, timedelta, timezone

from portfolio_simulation import run_shared_capital_portfolio


def candles(prices):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = []
    for i, price in enumerate(prices):
        rows.append({
            "timestamp": (start + timedelta(minutes=5 * i)).isoformat(),
            "open": float(price), "high": float(price) * 1.001,
            "low": float(price) * 0.999, "close": float(price),
        })
    return rows


class SharedCapitalPortfolioTests(unittest.TestCase):
    def test_simultaneous_signals_share_one_cash_pool_deterministically(self):
        btc = candles([100, 100, 100])
        eth = candles([200, 200, 200])
        result = run_shared_capital_portfolio(
            {"KRW-ETH": eth, "KRW-BTC": btc},
            {"KRW-ETH": [True, False, False], "KRW-BTC": [True, False, False]},
            starting_cash=1_000_000, fee_rate=0, slippage_rate=0,
        )
        self.assertEqual(result["entry_count"], 2)
        self.assertAlmostEqual(result["equity_curve"][1]["cash"], 640_000)
        self.assertEqual(result["equity_curve"][1]["open_positions"], 2)
        self.assertEqual(result["market_attribution"]["KRW-BTC"]["closed_trade_count"], 0)
        self.assertEqual(result["market_attribution"]["KRW-ETH"]["closed_trade_count"], 0)
        self.assertEqual(result["capital_model"].split(";")[0], "one shared cash pool")

    def test_stop_exit_is_recorded_and_cash_returns_to_pool(self):
        rows = candles([100, 100, 97])
        result = run_shared_capital_portfolio(
            {"KRW-BTC": rows}, {"KRW-BTC": [True, False, False]},
            starting_cash=100_000, fee_rate=0, slippage_rate=0,
        )
        self.assertEqual(result["closed_trade_count"], 1)
        self.assertEqual(result["closed_trades"][0]["exit_legs"][0]["reason"], "stop")
        self.assertEqual(result["open_positions"], {})
        self.assertLess(result["final_equity"], 100_000)

    def test_rejects_non_mapping_signals_and_non_boolean_values(self):
        rows = candles([100, 100, 100])
        with self.assertRaisesRegex(ValueError, "signals_by_market"):
            run_shared_capital_portfolio({"KRW-BTC": rows}, None)
        for invalid in (1, 0, "false", None):
            with self.subTest(signal=invalid):
                with self.assertRaisesRegex(ValueError, "only booleans"):
                    run_shared_capital_portfolio(
                        {"KRW-BTC": rows}, {"KRW-BTC": [invalid, False, False]}
                    )

    def test_rejects_malformed_candle_and_signal_containers(self):
        valid_signals = [False, False, False]
        for invalid_candles in (None, "not candles", [None, None, None], [1, 2, 3]):
            with self.subTest(candles=invalid_candles):
                with self.assertRaises(ValueError):
                    run_shared_capital_portfolio(
                        {"KRW-BTC": invalid_candles},
                        {"KRW-BTC": valid_signals},
                    )

        valid_candles = candles([100, 100, 100])
        for invalid_signals in (None, "false"):
            with self.subTest(signals=invalid_signals):
                with self.assertRaises(ValueError):
                    run_shared_capital_portfolio(
                        {"KRW-BTC": valid_candles},
                        {"KRW-BTC": invalid_signals},
                    )

    def test_rejects_unsynchronized_market_timestamps(self):
        btc = candles([100, 100, 100])
        eth = candles([100, 100, 100])
        eth[1]["timestamp"] = (datetime.fromisoformat(eth[1]["timestamp"]) + timedelta(minutes=5)).isoformat()
        with self.assertRaisesRegex(ValueError, "identical synchronized timestamps"):
            run_shared_capital_portfolio(
                {"KRW-BTC": btc, "KRW-ETH": eth},
                {"KRW-BTC": [False] * 3, "KRW-ETH": [False] * 3},
            )


if __name__ == "__main__":
    unittest.main()
