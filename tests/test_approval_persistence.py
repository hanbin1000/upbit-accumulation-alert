import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import main
from approval_queue import create_pending_approval
from telegram_approval import process_telegram_updates


class ApprovalPersistenceTests(unittest.TestCase):
    def test_approved_callback_and_offset_survive_scanner_restart(self):
        now = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)
        candidate = {
            "market": "KRW-BTC",
            "price": 100_000_000,
            "entry_score": 91,
            "pattern": 84,
            "stop": 98_000_000,
            "target1": 103_000_000,
            "target2": 106_000_000,
            "budget": 100_000,
        }

        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "paper_state_v3.json"
            with patch.object(main, "STATE_FILE", str(state_path)):
                state = main.empty_state()
                request = create_pending_approval(
                    state, "KRW-BTC", candidate, now, ttl_seconds=600
                )
                nonce = request["entry"]["nonce"]
                update = {
                    "update_id": 41,
                    "callback_query": {
                        "id": "callback-persist-1",
                        "from": {"id": 123},
                        "message": {"chat": {"id": 123, "type": "private"}},
                        "data": f"paper:approve:KRW-BTC:{nonce}",
                    },
                }

                result = process_telegram_updates(state, [update], "123", now)
                self.assertEqual(result["approved_markets"], ["KRW-BTC"])
                main.save_state(state)

                # Simulate a fresh scheduled-run process loading the committed state.
                restarted = main.load_state()
                self.assertEqual(
                    restarted["pending_approvals"]["KRW-BTC"]["status"],
                    "approved",
                )
                self.assertEqual(restarted["telegram_update_offset"], 42)

                # A replay after restart cannot create a second approval event.
                replay = process_telegram_updates(restarted, [update], "123", now)
                self.assertEqual(replay["approved_markets"], [])
                self.assertEqual(
                    restarted["pending_approvals"]["KRW-BTC"]["status"],
                    "approved",
                )


    def test_expired_request_is_reissued_with_a_fresh_nonce(self):
        now = datetime(2026, 12, 8, 3, 0, tzinfo=timezone.utc)
        item = {
            "market": "KRW-BTC",
            "price": 100_000_000,
            "entry_score": 91,
            "pattern": 84,
            "stop": 98_000_000,
            "target1": 103_000_000,
            "target2": 106_000_000,
        }
        state = {
            "pending_approvals": {
                "KRW-BTC": {
                    "nonce": "abcdef123456",
                    "status": "expired",
                    "expires_at": "2026-12-08T02:59:00+00:00",
                    "candidate": {"market": "KRW-BTC", "price": 99_000_000},
                    "notification_sent": True,
                }
            }
        }
        response = unittest.mock.Mock()
        response.json.return_value = {
            "ok": True, "result": {"message_id": 77}
        }

        with patch.object(main, "TOKEN", "test-token"), \\
             patch.object(main, "CHAT_ID", "123"), \\
             patch.object(main, "now_utc", return_value=now), \\
             patch.object(main, "save_state"), \\
             patch.object(main.SESSION, "post", return_value=response) as post:
            sent = main.send_paper_approval_request(state, item, 100_000)

        self.assertTrue(sent)
        renewed = state["pending_approvals"]["KRW-BTC"]
        self.assertEqual(renewed["status"], "pending")
        self.assertNotEqual(renewed["nonce"], "abcdef123456")
        self.assertEqual(renewed["message_id"], 77)
        self.assertTrue(renewed["notification_sent"])
        self.assertEqual(
            renewed["candidate"]["price"], 100_000_000
        )
        self.assertEqual(
            renewed["expires_at"], (now + main.timedelta(minutes=10)).isoformat()
        )
        payload = post.call_args.kwargs["json"]
        callback_data = payload["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.assertEqual(
            callback_data, f"paper:approve:KRW-BTC:{renewed['nonce']}"
        )


if __name__ == "__main__":
    unittest.main()
