import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import main


class AtomicPaperEntryCommitTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "cash": 1_000_000,
            "positions": {},
            "pending_approvals": {
                "KRW-BTC": {
                    "status": "approved",
                    "consumed_at": None,
                }
            },
        }
        self.position = {
            "trade_id": "KRW-BTC|2026-12-06T03:00:00+00:00",
            "entry": 100.1,
            "quantity": 1998.0,
            "cost_remaining": 200_000,
            "stop": 98.098,
            "target1": 103.103,
            "target2": 106.106,
        }
        self.now = main.datetime(2026, 12, 6, 3, 0, tzinfo=main.timezone.utc)

    def test_approval_cash_and_position_are_persisted_as_one_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "paper_state_v3.json"
            with patch.object(main, "STATE_FILE", str(path)):
                result = main.commit_paper_entry(
                    self.state, "KRW-BTC", self.position, 200_000, self.now
                )
                self.assertTrue(result)
                self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "consumed")
                self.assertEqual(self.state["cash"], 800_000)
                self.assertEqual(self.state["positions"]["KRW-BTC"], self.position)
                persisted = main.load_state()
                self.assertEqual(persisted["pending_approvals"]["KRW-BTC"]["status"], "consumed")
                self.assertEqual(persisted["cash"], 800_000)
                self.assertEqual(persisted["positions"]["KRW-BTC"], self.position)

    def test_failed_persistence_leaves_approval_cash_and_positions_unchanged(self):
        before = main.copy.deepcopy(self.state)
        with patch.object(main, "save_state", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                main.commit_paper_entry(
                    self.state, "KRW-BTC", self.position, 200_000, self.now
                )
        self.assertEqual(self.state, before)

    def test_duplicate_consumed_or_existing_position_is_rejected(self):
        self.state["pending_approvals"]["KRW-BTC"]["status"] = "consumed"
        self.assertFalse(main.commit_paper_entry(
            self.state, "KRW-BTC", self.position, 200_000, self.now
        ))
        self.state["pending_approvals"]["KRW-BTC"]["status"] = "approved"
        self.state["positions"]["KRW-BTC"] = self.position
        self.assertFalse(main.commit_paper_entry(
            self.state, "KRW-BTC", self.position, 200_000, self.now
        ))

    def test_full_portfolio_rejects_commit_without_mutating_state(self):
        self.state["positions"] = {
            f"KRW-COIN{i}": {"trade_id": f"existing-{i}"}
            for i in range(main.MAX_POSITIONS)
        }
        before = main.copy.deepcopy(self.state)
        with patch.object(main, "save_state") as save_state:
            self.assertFalse(main.commit_paper_entry(
                self.state, "KRW-BTC", self.position, 200_000, self.now
            ))
        self.assertEqual(self.state, before)
        save_state.assert_not_called()


    def test_boolean_cash_is_rejected_without_mutating_state(self):
        self.state["cash"] = True
        before = main.copy.deepcopy(self.state)
        with patch.object(main, "save_state") as save_state:
            self.assertFalse(main.commit_paper_entry(
                self.state, "KRW-BTC", self.position, 1, self.now
            ))
        self.assertEqual(self.state, before)
        save_state.assert_not_called()

    def test_invalid_position_financial_fields_are_rejected_without_mutation(self):
        for key, value in (("entry", float("nan")), ("quantity", True),
                           ("cost_remaining", float("inf")), ("stop", 0)):
            with self.subTest(field=key):
                position = dict(self.position)
                position[key] = value
                before = main.copy.deepcopy(self.state)
                with patch.object(main, "save_state") as save_state:
                    self.assertFalse(main.commit_paper_entry(
                        self.state, "KRW-BTC", position, 200_000, self.now
                    ))
                self.assertEqual(self.state, before)
                save_state.assert_not_called()

    def test_invalid_market_or_empty_trade_id_is_rejected(self):
        for market, position in (
            ("BTC-KRW", self.position),
            ("KRW-", self.position),
            ("KRW-btc", self.position),
            ("KRW-BTC/EVIL", self.position),
            ("KRW-BTC", {**self.position, "trade_id": ""}),
        ):
            with self.subTest(market=market):
                before = main.copy.deepcopy(self.state)
                with patch.object(main, "save_state") as save_state:
                    self.assertFalse(main.commit_paper_entry(
                        self.state, market, position, 200_000, self.now
                    ))
                self.assertEqual(self.state, before)
                save_state.assert_not_called()

    def test_invalid_budget_or_insufficient_cash_is_rejected(self):
        self.assertFalse(main.commit_paper_entry(
            self.state, "KRW-BTC", self.position, float("nan"), self.now
        ))
        self.assertFalse(main.commit_paper_entry(
            self.state, "KRW-BTC", self.position, 1_000_001, self.now
        ))
        self.assertEqual(self.state["pending_approvals"]["KRW-BTC"]["status"], "approved")
        self.assertEqual(self.state["cash"], 1_000_000)
        self.assertEqual(self.state["positions"], {})


if __name__ == "__main__":
    unittest.main()
