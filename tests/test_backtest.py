import unittest

from backtest import run_backtest


def candle(open_, high, low, close):
    return {"open": open_, "high": high, "low": low, "close": close}


class BacktestTests(unittest.TestCase):
    def test_signal_enters_on_next_open_not_signal_close(self):
        rows = [candle(100, 101, 99, 100), candle(110, 111, 109, 110)]
        result = run_backtest(rows, [True, False], starting_cash=100000,
                              position_fraction=0.5, fee_rate=0, slippage_rate=0)
        self.assertTrue(result["open_position"])
        self.assertEqual(result["trades"], [])
        self.assertAlmostEqual(result["equity_curve"][1]["equity"], 100000)

    def test_stop_wins_when_stop_and_target_both_touch_same_candle(self):
        rows = [candle(100, 100, 100, 100), candle(100, 110, 90, 100)]
        result = run_backtest(rows, [True, False], starting_cash=100000,
                              position_fraction=0.5, stop_pct=0.05,
                              target_pct=0.05, fee_rate=0, slippage_rate=0)
        self.assertEqual(result["closed_trades"][0]["reason"], "stop")
        self.assertAlmostEqual(result["closed_trades"][0]["exit_price"], 95)

    def test_costs_make_flat_round_trip_negative(self):
        rows = [candle(100, 100, 100, 100), candle(100, 110, 99, 105)]
        result = run_backtest(rows, [True, False], starting_cash=100000,
                              position_fraction=0.5, target_pct=0.001)
        self.assertEqual(result["closed_trades"][0]["reason"], "target")
        self.assertLess(result["closed_trades"][0]["pnl"], 0)

    def test_signal_on_last_candle_does_not_look_ahead(self):
        rows = [candle(100, 101, 99, 100)]
        result = run_backtest(rows, [True], starting_cash=100000)
        self.assertFalse(result["open_position"])
        self.assertEqual(result["closed_trades"], [])

    def test_invalid_ohlc_is_rejected(self):
        with self.assertRaises(ValueError):
            run_backtest([candle(100, 90, 95, 98)], [False])

    def test_signal_length_must_match_candles(self):
        with self.assertRaises(ValueError):
            run_backtest([candle(100, 101, 99, 100)], [])

    def test_open_position_is_marked_with_exit_costs(self):
        rows = [candle(100, 100, 100, 100), candle(100, 101, 99, 100)]
        result = run_backtest(rows, [True, False], starting_cash=100000,
                              position_fraction=0.5)
        self.assertTrue(result["open_position"])
        self.assertLess(result["final_equity"], 100000)


if __name__ == "__main__":
    unittest.main()
