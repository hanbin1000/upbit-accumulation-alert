import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import main


class ConsumeApprovalBeforeFillTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "cash": 1_000_000,
            "pending_approvals": {
                "KRW-BTC": {
                    "status": "approved",
                    "consumed_at": None,
                }
            },
        }

    def test_consumption_is_persisted_before_state_is_updated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "paper_state_v3.json"
            with patch.object(main, "STATE_FILE", str(path)):
                result = main.consume_paper_approval_before_fill(
                    self.state, "KRW-BTC",
                    main.datetime(2026, 12, 6, 3, 0, tzinfo=main.timezone.utc),
                )
                self.assertTrue(result)
                self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "consumed")
                persisted = main.load_state()
                self.assertEqual(persisted["pending_approvals"]["KRW-BTC"]["status"], "consumed")

    def test_failed_persistence_does_not_consume_live_approval(self):
        with patch.object(main, "save_state", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                main.consume_paper_approval_before_fill(self.state, "KRW-BTC")
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "approved")

    def test_already_consumed_or_missing_approval_is_rejected(self):
        self.state["pending_approvals"]["KRW-BTC"]["status"] = "consumed"
        self.assertFalse(main.consume_paper_approval_before_fill(self.state, "KRW-BTC"))
        self.assertFalse(main.consume_paper_approval_before_fill(self.state, "KRW-ETH"))


if __name__ == "__main__":
    unittest.main()
