import unittest

from risk_gate import approve_entry, count_consecutive_losing_lifecycles


class StrictNumericRiskValidationTests(unittest.TestCase):
    def setUp(self):
        self.candidate = {
            "market": "KRW-BTC",
            "entry_score": 90,
            "pattern": 75,
        }

    def test_valid_numeric_inputs_still_pass(self):
        result = approve_entry(
            self.candidate, 500_000, {}, 0, consecutive_losses=0
        )
        self.assertTrue(result["approved"])
        self.assertEqual(result["budget"], 200_000)

    def test_boolean_values_are_not_accepted_as_numeric_risk_inputs(self):
        cases = [
            {"cash": True, "daily_realized_pnl": 0, "consecutive_losses": 0,
             "candidate": self.candidate, "expected": "가용 현금 부족 또는 금액 데이터 오류"},
            {"cash": 500_000, "daily_realized_pnl": True, "consecutive_losses": 0,
             "candidate": self.candidate, "expected": "일일 손익 데이터 오류"},
            {"cash": 500_000, "daily_realized_pnl": 0, "consecutive_losses": True,
             "candidate": self.candidate, "expected": "연속 손실 데이터 오류"},
            {"cash": 500_000, "daily_realized_pnl": 0, "consecutive_losses": 0,
             "candidate": {**self.candidate, "entry_score": True},
             "expected": "진입 점수 미달 또는 데이터 오류"},
            {"cash": 500_000, "daily_realized_pnl": 0, "consecutive_losses": 0,
             "candidate": {**self.candidate, "pattern": False},
             "expected": "패턴 점수 미달 또는 데이터 오류"},
        ]
        for case in cases:
            with self.subTest(expected=case["expected"]):
                result = approve_entry(
                    case["candidate"], case["cash"], {},
                    case["daily_realized_pnl"],
                    consecutive_losses=case["consecutive_losses"],
                )
                self.assertFalse(result["approved"])
                self.assertTrue(
                    any(case["expected"] in reason for reason in result["reasons"]),
                    result["reasons"],
                )

    def test_malformed_market_symbols_are_rejected(self):
        for market in ("KRW-", "KRW-btc", "KRW-BTC/EVIL", "KRW-비트코인"):
            with self.subTest(market=market):
                candidate = {**self.candidate, "market": market}
                result = approve_entry(
                    candidate, 500_000, {}, 0, consecutive_losses=0
                )
                self.assertFalse(result["approved"])
                self.assertIn("시장 코드 데이터 오류", result["reasons"])

    def test_corrupt_loss_history_returns_unknown_not_zero(self):
        malformed_histories = [
            [{"trade_id": "bad", "pnl": True}],
            [{"trade_id": "bad", "pnl": float("nan")}],
            [{"trade_id": "bad", "pnl": "not-a-number"}],
            [{"trade_id": "bad"}],
            [{"trade_id": "bad", "pnl": -100}, None],
        ]
        for history in malformed_histories:
            with self.subTest(history=history):
                self.assertIsNone(count_consecutive_losing_lifecycles(history, {}))

    def test_unknown_loss_streak_blocks_entry(self):
        history = [{"trade_id": "bad", "pnl": True}]
        losses = count_consecutive_losing_lifecycles(history, {})
        result = approve_entry(
            self.candidate, 500_000, {}, 0, consecutive_losses=losses
        )
        self.assertIsNone(losses)
        self.assertFalse(result["approved"])
        self.assertIn("연속 손실 데이터 오류", result["reasons"])

    def test_malformed_history_containers_block_loss_streak_calculation(self):
        self.assertIsNone(count_consecutive_losing_lifecycles({}, {}))
        self.assertIsNone(count_consecutive_losing_lifecycles([], []))
        self.assertIsNone(count_consecutive_losing_lifecycles([], {"KRW-BTC": []}))


if __name__ == "__main__":
    unittest.main()
