import unittest
from datetime import datetime, timedelta, timezone

from telegram_approval import process_telegram_updates


class TelegramCallbackTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)
        self.state = {
            "telegram_update_offset": 10,
            "pending_approvals": {
                "KRW-BTC": {
                    "nonce": "abcdef123456",
                    "status": "pending",
                    "expires_at": (self.now + timedelta(minutes=10)).isoformat(),
                }
            },
        }

    def callback(self, chat_id=123, sender_id=123, chat_type="private",
                 data="paper:approve:KRW-BTC:abcdef123456"):
        return {
            "update_id": 10,
            "callback_query": {
                "id": "callback-1",
                "from": {"id": sender_id},
                "message": {"chat": {"id": chat_id, "type": chat_type}},
                "data": data,
            },
        }

    def test_private_owner_callback_approves_and_advances_offset(self):
        result = process_telegram_updates(
            self.state, [self.callback()], "123", self.now
        )
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "approved")
        self.assertEqual(result["offset"], 11)
        self.assertEqual(result["approved_markets"], ["KRW-BTC"])
        self.assertEqual(result["acknowledgements"][0]["callback_query_id"], "callback-1")

    def test_other_sender_and_group_chat_are_rejected(self):
        wrong_sender = self.callback(sender_id=999)
        wrong_sender["update_id"] = 10
        process_telegram_updates(self.state, [wrong_sender], "123", self.now)
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "pending")
        group = self.callback(chat_type="group")
        group["update_id"] = 11
        process_telegram_updates(self.state, [group], "123", self.now)
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "pending")

    def test_wrong_nonce_and_replayed_callback_cannot_approve(self):
        wrong_nonce = self.callback(data="paper:approve:KRW-BTC:000000000000")
        process_telegram_updates(self.state, [wrong_nonce], "123", self.now)
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "pending")
        valid = self.callback()
        valid["update_id"] = 11
        process_telegram_updates(self.state, [valid], "123", self.now)
        replay = process_telegram_updates(self.state, [valid], "123", self.now)
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "approved")
        self.assertEqual(replay["approved_markets"], [])

    def test_expired_callback_does_not_approve(self):
        later = self.now + timedelta(minutes=11)
        result = process_telegram_updates(self.state, [self.callback()], "123", later)
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "expired")
        self.assertEqual(result["approved_markets"], [])


if __name__ == "__main__":
    unittest.main()
