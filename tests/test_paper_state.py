import json
import os
import tempfile
import unittest
from unittest.mock import patch

import main
from execution import PaperBroker


class PaperStateTests(unittest.TestCase):
    def test_state_round_trip_preserves_cash_and_positions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            state = main.empty_state()
            state["cash"] = 812_345
            state["positions"]["KRW-BTC"] = {
                "entry": 100_000,
                "quantity": 1.0,
                "cost_remaining": 100_000,
                "stop": 98_000,
                "target1": 103_000,
                "target2": 106_000,
                "target1_done": False,
            }
            with patch.object(main, "STATE_FILE", path):
                main.save_state(state)
                loaded = main.load_state()
            self.assertEqual(loaded["cash"], 812_345)
            self.assertIn("KRW-BTC", loaded["positions"])

    def test_corrupt_state_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{broken json")
            with patch.object(main, "STATE_FILE", path):
                with self.assertRaises(RuntimeError):
                    main.load_state()
            with open(path, "r", encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "{broken json")

    def test_daily_pnl_includes_estimated_open_position_exit_costs(self):
        broker = PaperBroker(fee_rate=0.0005, slippage_rate=0.001)
        state = {
            "daily_pnl_date": main.datetime.now(main.KST).date().isoformat(),
            "daily_realized_pnl": 0.0,
            "positions": {
                "KRW-BTC": {
                    "entry": 100_000,
                    "quantity": 1.0,
                    "cost_remaining": 100_000,
                }
            },
        }
        with patch.object(main, "PAPER_BROKER", broker):
            pnl = main.daily_pnl_including_open_positions(
                state, {"KRW-BTC": {"trade_price": 100_000}}
            )
        self.assertLess(pnl, 0.0)


if __name__ == "__main__":
    unittest.main()
