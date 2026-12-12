import json
import os
import tempfile
import unittest
from unittest.mock import patch

import main


class PaperTradingSafetyTests(unittest.TestCase):
    def test_state_defaults_are_safe_and_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "state.json")
            with patch.object(main, "STATE_FILE", path):
                state = main.load_state()
                self.assertEqual(state["pending"], {})
                self.assertEqual(state["positions"], {})
                self.assertEqual(state["closed"], [])
                self.assertEqual(state["update_offset"], 0)

    def test_state_save_and_reload_preserves_positions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "state.json")
            sample = {
                "pending": {},
                "positions": {"KRW-BTC": {"entry": 100000000, "remaining": 1.0}},
                "closed": [],
                "update_offset": 17,
            }
            with patch.object(main, "STATE_FILE", path):
                main.save_state(sample)
                loaded = main.load_state()
            self.assertEqual(loaded, sample)

    def test_closed_trade_statistics(self):
        stats = main.summarize_closed([
            {"return_pct": 3.0},
            {"return_pct": -1.0},
            {"return_pct": 0.0},
        ])
        self.assertEqual(stats["count"], 3)
        self.assertEqual(stats["wins"], 1)
        self.assertEqual(stats["losses"], 1)
        self.assertAlmostEqual(stats["win_rate"], 100 / 3)
        self.assertAlmostEqual(stats["sum_return"], 2.0)

    def test_candidate_rejects_insufficient_candles(self):
        self.assertIsNone(main.score_candidate([], {"market": "KRW-BTC"}))

    def test_pending_candidate_survives_empty_next_scan_until_expiry(self):
        now = 2_000_000_000
        state = {
            "pending": {"KRW-BTC": {"market": "KRW-BTC", "score": 80, "created_ts": now - 60}},
            "positions": {}, "closed": [], "rejected": {},
        }
        with patch.object(main.time, "time", return_value=now), patch.object(main, "send"):
            main.publish_candidates(state, [])
        self.assertIn("KRW-BTC", state["pending"])

    def test_refresh_does_not_extend_original_pending_expiry(self):
        now = 2_000_000_000
        state = {
            "pending": {"KRW-BTC": {"market": "KRW-BTC", "score": 70, "created_ts": now - 1700}},
            "positions": {}, "closed": [], "rejected": {},
        }
        refreshed = {"market": "KRW-BTC", "score": 95, "created_ts": now}
        with patch.object(main.time, "time", return_value=now), patch.object(main, "send"):
            main.publish_candidates(state, [refreshed])
        self.assertEqual(state["pending"]["KRW-BTC"]["created_ts"], now - 1700)

    def test_pending_candidate_expires_after_30_minutes(self):
        now = 2_000_000_000
        state = {
            "pending": {"KRW-BTC": {"market": "KRW-BTC", "score": 80, "created_ts": now - 1801}},
            "positions": {}, "closed": [], "rejected": {},
        }
        with patch.object(main.time, "time", return_value=now), patch.object(main, "send"):
            main.publish_candidates(state, [])
        self.assertNotIn("KRW-BTC", state["pending"])

    def test_rejected_candidate_is_suppressed_during_cooldown(self):
        now = 2_000_000_000
        state = {"pending": {}, "positions": {}, "closed": [], "rejected": {"KRW-BTC": now + 300}}
        candidate = {"market": "KRW-BTC", "score": 90, "created_ts": now}
        with patch.object(main.time, "time", return_value=now), patch.object(main, "send"):
            main.publish_candidates(state, [candidate])
        self.assertNotIn("KRW-BTC", state["pending"])

    def test_scanner_excludes_caution_markets_and_uses_100m_floor(self):
        source_path = os.path.join(os.path.dirname(main.__file__), "main.py")
        with open(source_path, encoding="utf-8") as file:
            source = file.read()
        self.assertIn('"isDetails": "true"', source)
        self.assertIn('m.get("market_warning", "NONE") != "CAUTION"', source)
        self.assertIn('acc_trade_price_24h"] < 100_000_000', source)

    def test_telegram_send_never_places_real_orders(self):
        source_path = os.path.join(os.path.dirname(main.__file__), "main.py")
        with open(source_path, encoding="utf-8") as file:
            source = file.read()
        self.assertNotIn("/v1/orders", source)
        self.assertNotIn("create_order", source)
        self.assertNotIn("buy_market_order", source)


if __name__ == "__main__":
    unittest.main()
