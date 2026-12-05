import os
import tempfile
import unittest
from unittest.mock import patch

import main


class NotificationOutboxTests(unittest.TestCase):
    def test_successful_delivery_removes_and_persists_message(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(directory, "paper_state_v3.json")
            state = {
                "pending_notifications": [
                    {"id": "one", "message": "test message"}
                ]
            }
            with patch.object(main, "STATE_FILE", state_path), patch.object(main, "send") as sender:
                main.flush_pending_notifications(state)
                sender.assert_called_once_with("test message")
                self.assertEqual(state["pending_notifications"], [])
                loaded = main.load_state()
                self.assertEqual(loaded["pending_notifications"], [])

    def test_failed_delivery_keeps_message_for_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(directory, "paper_state_v3.json")
            state = {
                "pending_notifications": [
                    {"id": "one", "message": "first"},
                    {"id": "two", "message": "second"},
                ]
            }
            with patch.object(main, "STATE_FILE", state_path), patch.object(
                main, "send", side_effect=[None, RuntimeError("Telegram unavailable")]
            ):
                with self.assertRaisesRegex(RuntimeError, "Telegram unavailable"):
                    main.flush_pending_notifications(state)
                self.assertEqual(
                    state["pending_notifications"],
                    [{"id": "two", "message": "second"}],
                )
                loaded = main.load_state()
                self.assertEqual(
                    loaded["pending_notifications"],
                    [{"id": "two", "message": "second"}],
                )


if __name__ == "__main__":
    unittest.main()
