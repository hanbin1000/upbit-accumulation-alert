import unittest

from risk_gate import approve_entry, count_consecutive_losing_lifecycles


class ConsecutiveLossLedgerIntegrityTests(unittest.TestCase):
    def test_valid_partial_exits_are_grouped_by_lifecycle(self):
        rows = [
            {"trade_id": "trade-a", "pnl": -100},
            {"trade_id": "trade-a", "pnl": 20},
            {"trade_id": "trade-b", "pnl": -50},
        ]
        self.assertEqual(count_consecutive_losing_lifecycles(rows), 2)

    def test_open_lifecycle_is_not_counted_as_completed(self):
        rows = [
            {"trade_id": "trade-a", "pnl": -100},
            {"trade_id": "trade-b", "pnl": -50},
        ]
        self.assertEqual(
            count_consecutive_losing_lifecycles(
                rows, {"KRW-AAA": {"trade_id": "trade-b"}}
            ),
            1,
        )

    def test_malformed_ledger_returns_unknown_not_zero(self):
        self.assertIsNone(count_consecutive_losing_lifecycles(None))
        self.assertIsNone(count_consecutive_losing_lifecycles([{"trade_id": "x"}]))
        self.assertIsNone(count_consecutive_losing_lifecycles([{"pnl": "broken"}]))
        self.assertIsNone(count_consecutive_losing_lifecycles([{"pnl": float("nan")}]))
        self.assertIsNone(count_consecutive_losing_lifecycles([None]))

    def test_unknown_loss_streak_blocks_entry(self):
        candidate = {
            "market": "KRW-BTC",
            "entry_score": 95,
            "pattern": 80,
        }
        result = approve_entry(
            candidate,
            cash=1_000_000,
            open_positions={},
            daily_realized_pnl=0,
            consecutive_losses=None,
        )
        self.assertFalse(result["approved"])
        self.assertIn("연속 손실 데이터 오류", result["reasons"])
        self.assertEqual(result["budget"], 0)


if __name__ == "__main__":
    unittest.main()
