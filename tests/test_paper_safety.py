import json
import os
import tempfile
import unittest
from unittest.mock import patch

import main


class PaperStateTests(unittest.TestCase):
    def test_state_round_trip_and_atomic_replace(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state.json")
            state = {
                "pending": {"KRW-BTC": {"score": 80}},
                "positions": {},
                "closed": [],
                "update_offset": 12,
            }
            with patch.object(main, "STATE_FILE", path):
                main.save_state(state)
                self.assertEqual(main.load_state(), state)
                self.assertTrue(os.path.exists(path))
                self.assertFalse(os.path.exists(path + ".tmp"))

    def test_legacy_state_gets_missing_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"positions": {}}, handle)
            with patch.object(main, "STATE_FILE", path):
                state = main.load_state()
            self.assertEqual(state["pending"], {})
            self.assertEqual(state["closed"], [])
            self.assertEqual(state["update_offset"], 0)


class PaperRiskTests(unittest.TestCase):
    def test_first_target_sells_half_in_simulation_only(self):
        state = {
            "positions": {
                "KRW-BTC": {
                    "market": "KRW-BTC",
                    "entry": 100.0,
                    "remaining": 1.0,
                    "stop": 98.0,
                    "target1": 103.0,
                    "target2": 106.0,
                    "target1_done": False,
                    "realized_pct": 0.0,
                }
            },
            "closed": [],
        }
        with patch.object(main, "api", return_value=[{"trade_price": 104.0}]), patch.object(main, "send") as send:
            main.monitor_positions(state)
        position = state["positions"]["KRW-BTC"]
        self.assertTrue(position["target1_done"])
        self.assertEqual(position["remaining"], 0.5)
        self.assertAlmostEqual(position["realized_pct"], 2.0)
        send.assert_called_once()
        self.assertEqual(state["closed"], [])

    def test_stop_closes_virtual_position_and_records_loss(self):
        state = {
            "positions": {
                "KRW-BTC": {
                    "market": "KRW-BTC",
                    "entry": 100.0,
                    "remaining": 1.0,
                    "stop": 98.0,
                    "target1": 103.0,
                    "target2": 106.0,
                    "target1_done": False,
                    "realized_pct": 0.0,
                }
            },
            "closed": [],
        }
        with patch.object(main, "api", return_value=[{"trade_price": 97.0}]), patch.object(main, "send"):
            main.monitor_positions(state)
        self.assertNotIn("KRW-BTC", state["positions"])
        self.assertEqual(len(state["closed"]), 1)
        self.assertEqual(state["closed"][0]["reason"], "stop")
        self.assertAlmostEqual(state["closed"][0]["return_pct"], -3.0)


class PaperStatisticsTests(unittest.TestCase):
    def test_statistics_handle_mixed_results(self):
        stats = main.summarize_closed([
            {"return_pct": 4.0}, {"return_pct": -2.0}, {"return_pct": 1.0},
        ])
        self.assertEqual(stats["count"], 3)
        self.assertEqual(stats["wins"], 2)
        self.assertEqual(stats["losses"], 1)
        self.assertAlmostEqual(stats["win_rate"], 200 / 3)
        self.assertAlmostEqual(stats["average_return"], 1.0)
        self.assertAlmostEqual(stats["sum_return"], 3.0)
        self.assertAlmostEqual(stats["profit_factor"], 2.5)

    def test_empty_statistics_are_safe(self):
        stats = main.summarize_closed([])
        self.assertEqual(stats["count"], 0)
        self.assertEqual(stats["win_rate"], 0.0)
        self.assertEqual(stats["average_return"], 0.0)
        self.assertEqual(stats["profit_factor"], 0.0)


if __name__ == "__main__":
    unittest.main()
