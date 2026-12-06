import unittest
from unittest.mock import Mock, patch
import requests

import main


class ApprovalPollPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "telegram_update_offset": 10,
            "pending_approvals": {
                "KRW-BTC": {
                    "nonce": "abcdef123456",
                    "status": "pending",
                    "expires_at": "2026-12-06T03:10:00+00:00",
                }
            },
        }
        self.update = {
            "update_id": 10,
            "callback_query": {
                "id": "callback-1",
                "from": {"id": 123},
                "message": {"chat": {"id": 123, "type": "private"}},
                "data": "paper:approve:KRW-BTC:abcdef123456",
            },
        }

    def test_persistence_failure_does_not_mutate_live_approval_or_offset(self):
        response = Mock()
        response.json.return_value = {"ok": True, "result": [self.update]}
        with patch.object(main, "TOKEN", "test-token"), \
             patch.object(main, "CHAT_ID", "123"), \
             patch.object(main.SESSION, "get", return_value=response), \
             patch.object(main, "now_utc", return_value=main.datetime(2026, 12, 6, 3, 0, tzinfo=main.timezone.utc)), \
             patch.object(main, "save_state", side_effect=OSError("disk full")), \
             patch.object(main.SESSION, "post") as post:
            with self.assertRaises(OSError):
                main.poll_telegram_approval_callbacks(self.state)

        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "pending")
        self.assertEqual(self.state["telegram_update_offset"], 10)
        post.assert_not_called()

    def test_successful_persistence_commits_before_callback_acknowledgement(self):
        response = Mock()
        response.json.return_value = {"ok": True, "result": [self.update]}
        events = []

        def save(staged):
            events.append(("save", staged["pending_approvals"]["KRW-BTC"]["status"],
                           staged["telegram_update_offset"]))

        def acknowledge(*args, **kwargs):
            events.append(("ack", self.state["pending_approvals"]["KRW-BTC"]["status"],
                           self.state["telegram_update_offset"]))
            ack = Mock()
            ack.raise_for_status.return_value = None
            return ack

        with patch.object(main, "TOKEN", "test-token"), \
             patch.object(main, "CHAT_ID", "123"), \
             patch.object(main.SESSION, "get", return_value=response), \
             patch.object(main, "now_utc", return_value=main.datetime(2026, 12, 6, 3, 0, tzinfo=main.timezone.utc)), \
             patch.object(main, "save_state", side_effect=save), \
             patch.object(main.SESSION, "post", side_effect=acknowledge):
            main.poll_telegram_approval_callbacks(self.state)

        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "approved")
        self.assertEqual(self.state["telegram_update_offset"], 11)
        self.assertEqual(events[0], ("save", "approved", 11))
        self.assertEqual(events[1], ("ack", "approved", 11))

    def test_telegram_api_error_does_not_change_approval_state(self):
        response = Mock()
        response.json.return_value = {"ok": False, "description": "temporary failure"}
        with patch.object(main, "TOKEN", "test-token"), \
             patch.object(main, "CHAT_ID", "123"), \
             patch.object(main.SESSION, "get", return_value=response):
            with self.assertRaises(RuntimeError):
                main.poll_telegram_approval_callbacks(self.state)

        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "pending")
        self.assertEqual(self.state["telegram_update_offset"], 10)


if __name__ == "__main__":
    unittest.main()
