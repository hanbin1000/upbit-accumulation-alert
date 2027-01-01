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

    def test_boolean_numeric_inputs_are_rejected(self):
        rows = [candle(100, 101, 99, 100)]
        with self.assertRaisesRegex(ValueError, "starting_cash"):
            run_backtest(rows, [False], starting_cash=True)
        with self.assertRaisesRegex(ValueError, "open"):
            run_backtest([candle(True, 101, 99, 100)], [False])
        with self.assertRaisesRegex(ValueError, "fee_rate"):
            run_backtest(rows, [False], fee_rate=True)

    def test_signal_length_must_match_candles(self):
        with self.assertRaises(ValueError):
            run_backtest([candle(100, 101, 99, 100)], [])

    def test_open_position_is_marked_with_exit_costs(self):
        rows = [candle(100, 100, 100, 100), candle(100, 101, 99, 100)]
        result = run_backtest(rows, [True, False], starting_cash=100000,
                              position_fraction=0.5)
        self.assertTrue(result["open_position"])
        self.assertLess(result["final_equity"], 100000)

    def test_default_staged_targets_match_paper_engine_and_group_lifecycle(self):
        rows = [
            candle(100, 100, 100, 100),
            candle(100, 104, 99, 103),
            candle(104, 107, 104, 106),
        ]
        result = run_backtest(rows, [True, False, False], starting_cash=100000,
                              position_fraction=0.5, fee_rate=0, slippage_rate=0)
        self.assertEqual(result["closed_trade_count"], 1)
        self.assertEqual(result["exit_leg_count"], 2)
        self.assertEqual([leg["reason"] for leg in result["exit_legs"]], ["target1", "target"])
        self.assertAlmostEqual(result["closed_trades"][0]["pnl"], 2250)
        self.assertAlmostEqual(result["final_equity"], 102250)
        self.assertEqual(result["closed_trades"][0]["reason"], "target")

    def test_stop_closes_remaining_half_after_first_target(self):
        rows = [
            candle(100, 100, 100, 100),
            candle(100, 104, 99, 103),
            candle(100, 101, 97, 98),
        ]
        result = run_backtest(rows, [True, False, False], starting_cash=100000,
                              position_fraction=0.5, fee_rate=0, slippage_rate=0)
        self.assertEqual(result["exit_leg_count"], 2)
        self.assertEqual([leg["reason"] for leg in result["exit_legs"]], ["target1", "stop"])
        self.assertEqual(result["closed_trades"][0]["reason"], "stop")
        self.assertAlmostEqual(result["closed_trades"][0]["pnl"], 250)
        self.assertAlmostEqual(result["final_equity"], 100250)

    def test_partial_position_is_marked_to_market_after_first_target(self):
        rows = [
            candle(100, 100, 100, 100),
            candle(100, 104, 99, 102),
        ]
        result = run_backtest(rows, [True, False], starting_cash=100000,
                              position_fraction=0.5, fee_rate=0, slippage_rate=0)
        self.assertTrue(result["open_position"])
        self.assertTrue(result["open_position_state"]["target1_done"])
        self.assertAlmostEqual(result["open_position_state"]["remaining_cost"], 25000)
        self.assertAlmostEqual(result["final_equity"], 101250)

    def test_invalid_target_fraction_is_rejected(self):
        rows = [candle(100, 100, 100, 100)]
        with self.assertRaises(ValueError):
            run_backtest(rows, [False], target1_fraction=1.0)


if __name__ == "__main__":
    unittest.main()
