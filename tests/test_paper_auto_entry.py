import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import main


class PaperAutoEntryCommitTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "cash": 1_000_000,
            "positions": {},
            "pending_approvals": {},
            "paper_auto_decisions": [],
        }
        self.position = {
            "trade_id": "paper-auto-test-1",
            "entry": 100.0,
            "quantity": 10.0,
            "entry_mode": "paper_auto",
        }

    def test_auto_entry_commits_without_telegram_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(main, "STATE_FILE", os.path.join(directory, "state.json")):
                committed = main.commit_paper_entry(
                    self.state, "KRW-TEST", self.position, 1_000,
                    now=datetime(2026, 12, 22, tzinfo=timezone.utc),
                    entry_mode="paper_auto",
                )
                self.assertTrue(committed)
                self.assertEqual(self.state["cash"], 999_000)
                self.assertIn("KRW-TEST", self.state["positions"])
                self.assertEqual(
                    self.state["paper_auto_decisions"][0]["decision"],
                    "paper_auto_entry_committed",
                )
                self.assertTrue(os.path.exists(main.STATE_FILE))

    def test_auto_entry_is_idempotently_blocked_for_existing_position(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(main, "STATE_FILE", os.path.join(directory, "state.json")):
                self.assertTrue(main.commit_paper_entry(
                    self.state, "KRW-TEST", self.position, 1_000,
                    entry_mode="paper_auto",
                ))
                cash_after_first = self.state["cash"]
                self.assertFalse(main.commit_paper_entry(
                    self.state, "KRW-TEST", self.position, 1_000,
                    entry_mode="paper_auto",
                ))
                self.assertEqual(self.state["cash"], cash_after_first)
                self.assertEqual(len(self.state["paper_auto_decisions"]), 1)

    def test_auto_entry_persistence_failure_leaves_live_state_unchanged(self):
        original = {
            "cash": self.state["cash"],
            "positions": dict(self.state["positions"]),
            "pending_approvals": dict(self.state["pending_approvals"]),
            "paper_auto_decisions": list(self.state["paper_auto_decisions"]),
        }
        with patch.object(main, "save_state", side_effect=OSError("disk unavailable")):
            with self.assertRaises(OSError):
                main.commit_paper_entry(
                    self.state, "KRW-TEST", self.position, 1_000,
                    entry_mode="paper_auto",
                )
        self.assertEqual(self.state, original)

    def test_auto_entry_rejects_invalid_mode_and_insufficient_cash(self):
        self.assertFalse(main.commit_paper_entry(
            self.state, "KRW-TEST", self.position, 1_000,
            entry_mode="unknown",
        ))
        self.assertFalse(main.commit_paper_entry(
            self.state, "KRW-TEST", self.position, 1_000_001,
            entry_mode="paper_auto",
        ))
        self.assertEqual(self.state["cash"], 1_000_000)
        self.assertEqual(self.state["positions"], {})


if __name__ == "__main__":
    unittest.main()
