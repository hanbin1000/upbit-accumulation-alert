import unittest
from datetime import datetime, timedelta, timezone

from approval_queue import create_pending_approval, expire_pending_approvals


class ApprovalQueueTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        self.candidate = {
            "market": "KRW-BTC", "price": 100_000_000,
            "entry_score": 91, "pattern": 84, "budget": 100000,
            "stop": 98_000_000, "target1": 103_000_000,
            "target2": 106_000_000, "private_extra": "must not persist",
        }
        self.state = {}

    def test_create_pending_request_and_paper_only_keyboard(self):
        result = create_pending_approval(
            self.state, "KRW-BTC", self.candidate, self.now, 600
        )
        self.assertIsNotNone(result)
        entry = result["entry"]
        self.assertEqual(entry["status"], "pending")
        self.assertEqual(len(entry["nonce"]), 12)
        self.assertNotIn("private_extra", entry["candidate"])
        self.assertEqual(entry["candidate"]["budget"], 100000)
        buttons = result["reply_markup"]["inline_keyboard"][0]
        self.assertTrue(all(b["callback_data"].startswith("paper:") for b in buttons))

    def test_active_request_is_not_replaced(self):
        first = create_pending_approval(
            self.state, "KRW-BTC", self.candidate, self.now, 600
        )
        second = create_pending_approval(
            self.state, "KRW-BTC", self.candidate, self.now + timedelta(seconds=30), 600
        )
        self.assertIsNone(second)
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["nonce"],
                         first["entry"]["nonce"])

    def test_expired_request_can_be_replaced(self):
        first = create_pending_approval(
            self.state, "KRW-BTC", self.candidate, self.now, 60
        )
        later = self.now + timedelta(seconds=61)
        second = create_pending_approval(
            self.state, "KRW-BTC", self.candidate, later, 60
        )
        self.assertNotEqual(first["entry"]["nonce"], second["entry"]["nonce"])

    def test_expiry_marks_only_due_pending_requests(self):
        create_pending_approval(
            self.state, "KRW-BTC", self.candidate, self.now, 60
        )
        self.state["pending_approvals"]["KRW-ETH"] = {
            "status": "approved", "expires_at": self.now.isoformat()
        }
        expired = expire_pending_approvals(
            self.state, self.now + timedelta(seconds=60)
        )
        self.assertEqual(expired, ["KRW-BTC"])
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "expired")
        self.assertEqual(self.state["pending_approvals"]["KRW-ETH"]["status"], "approved")

    def test_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            create_pending_approval(self.state, "KRW/BTC", self.candidate, self.now)
        with self.assertRaises(ValueError):
            create_pending_approval(self.state, "KRW-BTC", {"market": "KRW-ETH"}, self.now)
        with self.assertRaises(ValueError):
            create_pending_approval(self.state, "KRW-BTC", self.candidate, self.now, 3601)
        with self.assertRaises(ValueError):
            create_pending_approval(self.state, "KRW-BTC", self.candidate,
                                    self.now.replace(tzinfo=None), 600)


if __name__ == "__main__":
    unittest.main()
