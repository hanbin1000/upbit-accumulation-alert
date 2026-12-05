import os
import tempfile
import unittest
from unittest.mock import patch

import main


class ScannerNotificationIntegrationTests(unittest.TestCase):
    def run_minimal_scan(self, state_path, send_side_effect=None):
        def fake_api(path, params=None, retries=3):
            if path == "/market/all":
                return [{"market": "KRW-BTC"}]
            if path == "/ticker":
                return [{
                    "market": "KRW-BTC",
                    "acc_trade_price_24h": 1,
                    "signed_change_rate": 0.0,
                    "trade_price": 100_000_000,
                }]
            raise AssertionError(f"Unexpected API path: {path}")

        with patch.object(main, "STATE_FILE", state_path), patch.object(
            main, "api", side_effect=fake_api
        ), patch.object(main, "send", side_effect=send_side_effect) as sender:
            main.main()
        return sender

    def test_scan_persists_state_and_clears_outbox_after_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            sender = self.run_minimal_scan(path)
            sender.assert_called_once()
            state = main.load_state()
            self.assertEqual(state["pending_notifications"], [])
            self.assertEqual(len(state["equity_snapshots"]), 1)

    def test_scan_keeps_notification_when_telegram_delivery_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "paper_state_v3.json")
            with self.assertRaisesRegex(RuntimeError, "Telegram unavailable"):
                self.run_minimal_scan(
                    path, send_side_effect=RuntimeError("Telegram unavailable")
                )
            state = main.load_state()
            self.assertEqual(len(state["pending_notifications"]), 1)
            self.assertIn("업비트 3단계 매집 검색", state["pending_notifications"][0]["message"])


if __name__ == "__main__":
    unittest.main()
