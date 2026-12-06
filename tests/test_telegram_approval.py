import unittest
from datetime import datetime, timedelta, timezone
from telegram_approval import create_pending_approval, poll_approval_updates, approved_for_current_candidate

class Response:
    def __init__(self, payload): self.payload = payload
    def raise_for_status(self): pass
    def json(self): return self.payload

class Session:
    def __init__(self, updates=None): self.updates, self.posts = updates or [], []
    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        return Response({"ok": True, "result": {"message_id": 7}})
    def get(self, url, **kwargs): return Response({"ok": True, "result": self.updates})

class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)
        self.item = {"market": "KRW-ABC", "price": 100, "entry_score": 90, "pattern": 75}
        self.state = {}

    def test_request_buttons_and_persistence(self):
        session = Session()
        key = create_pending_approval(self.state, self.item, 100000, "token", "123", session, self.now)
        self.assertEqual(self.state["pending_approvals"][key]["status"], "pending")
        self.assertEqual(len(session.posts[0][1]["json"]["reply_markup"]["inline_keyboard"][0]), 2)

    def test_duplicate_pending_request_not_resent(self):
        session = Session()
        a = create_pending_approval(self.state, self.item, 100000, "token", "123", session, self.now)
        b = create_pending_approval(self.state, self.item, 100000, "token", "123", session, self.now)
        self.assertEqual(a, b)
        self.assertEqual(len(session.posts), 1)

    def test_valid_callback_approves_and_advances_offset(self):
        session = Session([{"update_id": 55, "callback_query": {
            "id": "cb", "data": "paper:approve:abc",
            "message": {"chat": {"id": 123}}}}])
        self.state["pending_approvals"] = {"abc": {"status": "pending",
            "expires_at": (self.now + timedelta(minutes=10)).isoformat()}}
        saved = []
        count = poll_approval_updates(self.state, "token", "123", session, lambda s: saved.append(1), self.now)
        self.assertEqual(count, 1)
        self.assertEqual(self.state["pending_approvals"]["abc"]["status"], "approved")
        self.assertEqual(self.state["telegram_update_offset"], 56)
        self.assertTrue(saved)

    def test_wrong_chat_is_ignored(self):
        session = Session([{"update_id": 56, "callback_query": {
            "id": "cb", "data": "paper:approve:abc",
            "message": {"chat": {"id": 999}}}}])
        self.state["pending_approvals"] = {"abc": {"status": "pending",
            "expires_at": (self.now + timedelta(minutes=10)).isoformat()}}
        poll_approval_updates(self.state, "token", "123", session, lambda s: None, self.now)
        self.assertEqual(self.state["pending_approvals"]["abc"]["status"], "pending")

    def test_price_drift_invalidates_approval(self):
        self.state["pending_approvals"] = {"abc": {"market": "KRW-ABC", "status": "approved",
            "requested_price": 100, "expires_at": (self.now + timedelta(minutes=10)).isoformat()}}
        self.assertIsNotNone(approved_for_current_candidate(self.state, self.item, self.now))
        self.assertIsNone(approved_for_current_candidate(self.state, dict(self.item, price=103), self.now))
        self.assertEqual(self.state["pending_approvals"]["abc"]["status"], "stale")

    def test_missing_secrets_fail_closed(self):
        self.assertIsNone(create_pending_approval(self.state, self.item, 100000, "", "123", Session(), self.now))

if __name__ == "__main__": unittest.main()
