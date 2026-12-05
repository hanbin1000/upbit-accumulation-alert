import unittest
from datetime import datetime, timedelta, timezone

from telegram_approval import (
    approval_keyboard,
    apply_approval_callback,
    process_telegram_updates,
)


class TelegramApprovalPrimitiveTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        self.state = {"pending_approvals": {
            "KRW-BTC": {
                "nonce": "abcdef123456",
                "status": "pending",
                "expires_at": (self.now + timedelta(minutes=10)).isoformat(),
            }
        }}
        self.callback = {
            "id": "callback-1",
            "from": {"id": 12345},
            "message": {"chat": {"id": 12345, "type": "private"}},
            "data": "paper:approve:KRW-BTC:abcdef123456",
        }

    def test_keyboard_contains_only_paper_actions(self):
        buttons = approval_keyboard("KRW-BTC", "abcdef123456")["inline_keyboard"][0]
        self.assertEqual(len(buttons), 2)
        self.assertTrue(all(b["callback_data"].startswith("paper:") for b in buttons))
        self.assertIn(":approve:", buttons[0]["callback_data"])
        self.assertIn(":reject:", buttons[1]["callback_data"])

    def test_valid_private_chat_approval(self):
        result = apply_approval_callback(self.state, self.callback, "12345", self.now)
        self.assertEqual(result, "가상매수 승인 완료")
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "approved")

    def test_rejection_is_recorded(self):
        self.callback["data"] = "paper:reject:KRW-BTC:abcdef123456"
        result = apply_approval_callback(self.state, self.callback, "12345", self.now)
        self.assertEqual(result, "가상매수 거절 완료")
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "rejected")

    def test_foreign_chat_and_group_are_rejected(self):
        self.callback["message"]["chat"]["id"] = 999
        self.assertIn("거부", apply_approval_callback(self.state, self.callback, "12345", self.now))
        self.callback["message"]["chat"] = {"id": 12345, "type": "group"}
        self.assertIn("거부", apply_approval_callback(self.state, self.callback, "12345", self.now))
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "pending")

    def test_wrong_sender_is_rejected(self):
        self.callback["from"]["id"] = 777
        self.assertIn("거부", apply_approval_callback(self.state, self.callback, "12345", self.now))
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "pending")

    def test_nonce_mismatch_is_rejected(self):
        self.callback["data"] = "paper:approve:KRW-BTC:000000000000"
        self.assertIn("일치", apply_approval_callback(self.state, self.callback, "12345", self.now))
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "pending")

    def test_expired_request_cannot_be_approved(self):
        expired_now = self.now + timedelta(minutes=11)
        self.assertIn("만료", apply_approval_callback(self.state, self.callback, "12345", expired_now))
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "expired")

    def test_replay_is_rejected(self):
        apply_approval_callback(self.state, self.callback, "12345", self.now)
        self.assertIn("이미 처리", apply_approval_callback(self.state, self.callback, "12345", self.now))

    def test_invalid_market_or_nonce_cannot_create_markup(self):
        with self.assertRaises(ValueError):
            approval_keyboard("KRW/BTC", "abcdef123456")
        with self.assertRaises(ValueError):
            approval_keyboard("KRW-BTC", "not-a-nonce")

    def test_updates_are_ordered_and_offset_is_persisted(self):
        updates = [
            {"update_id": 12, "callback_query": dict(self.callback)},
            {"update_id": 10, "message": {"text": "ignored"}},
            {"update_id": 11, "callback_query": {
                **self.callback, "id": "callback-reject",
                "data": "paper:reject:KRW-BTC:abcdef123456",
            }},
        ]
        result = process_telegram_updates(self.state, updates, "12345", self.now)
        self.assertEqual(result["offset"], 13)
        self.assertEqual(self.state["telegram_update_offset"], 13)
        self.assertEqual(len(result["acknowledgements"]), 2)
        # Update 11 rejects first; update 12 is then correctly treated as replay.
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "rejected")
        self.assertEqual(result["approved_markets"], [])

    def test_duplicate_update_below_saved_offset_is_ignored(self):
        self.state["telegram_update_offset"] = 21
        result = process_telegram_updates(
            self.state,
            [{"update_id": 20, "callback_query": self.callback}],
            "12345",
            self.now,
        )
        self.assertEqual(result["offset"], 21)
        self.assertEqual(result["acknowledgements"], [])
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "pending")

    def test_approved_market_is_reported_but_never_executed(self):
        result = process_telegram_updates(
            self.state,
            [{"update_id": 20, "callback_query": self.callback}],
            "12345",
            self.now,
        )
        self.assertEqual(result["approved_markets"], ["KRW-BTC"])
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "approved")


if __name__ == "__main__":
    unittest.main()
