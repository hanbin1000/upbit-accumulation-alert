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

    def test_rejects_boolean_numeric_configuration_and_ohlc(self):
        rows = candles([100, 100, 100])
        invalid_configs = (
            {"starting_cash": True}, {"position_fraction": False},
            {"stop_pct": True}, {"target1_pct": False},
            {"target_pct": True}, {"target1_fraction": False},
            {"fee_rate": True}, {"slippage_rate": False},
        )
        for config in invalid_configs:
            with self.subTest(config=config):
                with self.assertRaisesRegex(ValueError, "booleans"):
                    run_shared_capital_portfolio(
                        {"KRW-BTC": rows}, {"KRW-BTC": [False] * 3}, **config
                    )
        for field in ("open", "high", "low", "close"):
            bad_rows = candles([100, 100, 100])
            bad_rows[1][field] = True
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, "invalid candle"):
                    run_shared_capital_portfolio(
                        {"KRW-BTC": bad_rows}, {"KRW-BTC": [False] * 3}
                    )

    def test_stop_wins_when_stop_and_targets_share_one_candle(self):
        rows = candles([100, 100, 100])
        rows[1]["high"], rows[1]["low"] = 107, 97
        result = run_shared_capital_portfolio(
            {"KRW-BTC": rows}, {"KRW-BTC": [True, False, False]},
            starting_cash=100_000, fee_rate=0, slippage_rate=0,
        )
        self.assertEqual(result["closed_trade_count"], 1)
        self.assertEqual(
            [leg["reason"] for leg in result["closed_trades"][0]["exit_legs"]],
            ["stop"],
        )
        self.assertEqual(result["open_positions"], {})

    def test_staged_targets_close_half_then_remainder(self):
        rows = candles([100, 100, 100])
        rows[1]["high"], rows[1]["low"] = 100.5, 99.5
        rows[2]["high"], rows[2]["low"] = 107, 99
        result = run_shared_capital_portfolio(
            {"KRW-BTC": rows}, {"KRW-BTC": [True, False, False]},
            starting_cash=100_000, fee_rate=0, slippage_rate=0,
        )
        trade = result["closed_trades"][0]
        self.assertEqual(result["closed_trade_count"], 1)
        self.assertEqual(
            [leg["reason"] for leg in trade["exit_legs"]],
            ["target1", "target"],
        )
        self.assertAlmostEqual(sum(leg["proceeds"] for leg in trade["exit_legs"]), 20_900)
        self.assertEqual(result["open_positions"], {})

    def test_rejects_non_boolean_signal_values(self):
        rows = candles([100, 100, 100])
        for invalid_signal in ("false", 0, 1, None):
            with self.subTest(signal=invalid_signal):
                with self.assertRaisesRegex(ValueError, "signals must contain only booleans"):
                    run_shared_capital_portfolio(
                        {"KRW-BTC": rows},
                        {"KRW-BTC": [False, invalid_signal, False]},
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
