import unittest

from paper_run_report import build_paper_run_report


class PaperRunReportTests(unittest.TestCase):
    def test_reports_latest_batch_account_and_pending_approvals(self):
        state = {
            "starting_equity": 1_000_000,
            "daily_realized_pnl": -12_000,
            "max_drawdown_pct": 4.25,
            "equity_snapshots": [
                {"timestamp": "2026-12-07T09:00:00+00:00", "equity": 990_000},
                {"timestamp": "2026-12-07T09:05:00+00:00", "equity": 1_010_000},
            ],
            "closed_trades": [
                {"trade_id": "btc-1", "pnl": 500},
                {"trade_id": "eth-open", "pnl": -100},
            ],
            "positions": {"KRW-ETH": {"trade_id": "eth-open"}},
            "pending_approvals": {
                "KRW-BCH": {"status": "pending"},
                "KRW-BTC": {"status": "consumed"},
            },
        }
        audit = [
            {"scanned_at_utc": "2026-12-07T09:00:00+00:00", "market": "KRW-OLD", "eligible": True, "reason": "candidate", "scores": {"entry_score": 88, "pattern": 70}, "category": "old"},
            {"scanned_at_utc": "2026-12-07T09:05:00+00:00", "market": "KRW-BTC", "eligible": True, "reason": "candidate", "scores": {"entry_score": 91, "pattern": 78}, "category": "strong"},
            {"scanned_at_utc": "2026-12-07T09:05:20+00:00", "market": "KRW-ETH", "eligible": False, "reason": "volume_ratio_below_1_5"},
        ]
        report = build_paper_run_report(state, audit)
        self.assertEqual(report["latest_marked_equity_krw"], 1_010_000)
        self.assertAlmostEqual(report["latest_return_pct"], 1.0)
        self.assertEqual(report["realized_pnl_from_exit_ledger_krw"], 400)
        self.assertEqual(report["completed_lifecycles_estimate"], 1)
        self.assertEqual(report["open_positions"], ["KRW-ETH"])
        self.assertEqual(report["risk_controls"]["daily_loss_used_krw"], 12_000)
        self.assertEqual(report["risk_controls"]["daily_loss_remaining_krw"], 18_000)
        self.assertEqual(report["risk_controls"]["consecutive_losing_lifecycles"], 0)
        self.assertEqual(report["risk_controls"]["max_drawdown_pct_recorded"], 4.25)
        self.assertEqual(report["risk_controls"]["position_slots_remaining"], 4)
        self.assertEqual(report["approval_status_counts"]["pending"], 1)
        self.assertEqual(report["account_integrity"]["status"], "review_required")
        self.assertEqual(report["account_integrity"]["unmatched_count"], 1)
        self.assertEqual(
            report["account_integrity"]["unmatched_consumed_approvals"][0]["market"],
            "KRW-BTC",
        )
        self.assertEqual(report["latest_scan"]["records"], 2)
        self.assertEqual(report["latest_scan"]["eligible"], 1)
        self.assertEqual(report["latest_scan"]["candidates"][0]["market"], "KRW-BTC")
        self.assertIn("PAPER ONLY", report["markdown"])
        self.assertIn("일일 손실 잔여 18,000원", report["markdown"])

    def test_consecutive_losses_are_grouped_by_completed_lifecycle(self):
        state = {
            "daily_realized_pnl": 0,
            "closed_trades": [
                {"trade_id": "old-loss", "pnl": -500},
                {"trade_id": "new-loss-part-1", "pnl": -200},
                {"trade_id": "new-loss-part-1", "pnl": -300},
                {"trade_id": "new-win", "pnl": 100},
            ],
            "positions": {},
        }
        report = build_paper_run_report(state, [])
        self.assertEqual(report["risk_controls"]["consecutive_losing_lifecycles"], 0)

        state["closed_trades"].append({"trade_id": "latest-loss", "pnl": -50})
        report = build_paper_run_report(state, [])
        self.assertEqual(report["risk_controls"]["consecutive_losing_lifecycles"], 1)


    def test_consumed_approval_links_to_open_or_recently_closed_lifecycle(self):
        state = {
            "positions": {
                "KRW-BTC": {
                    "trade_id": "btc-open",
                    "opened_at": "2026-12-07T09:00:00+00:00",
                }
            },
            "pending_approvals": {
                "KRW-BTC": {
                    "status": "consumed",
                    "consumed_at": "2026-12-07T09:00:02+00:00",
                },
                "KRW-ETH": {
                    "status": "consumed",
                    "consumed_at": "2026-12-07T08:00:00+00:00",
                },
            },
            "closed_trades": [
                {
                    "market": "KRW-ETH",
                    "opened_at": "2026-12-07T08:00:03+00:00",
                    "closed_at": "2026-12-07T08:10:00+00:00",
                    "trade_id": "eth-closed",
                    "pnl": 100,
                }
            ],
        }
        integrity = build_paper_run_report(state, [])["account_integrity"]
        self.assertEqual(integrity["status"], "passed")
        self.assertEqual(integrity["consumed_approvals_checked"], 2)
        self.assertEqual(integrity["unmatched_count"], 0)

    def test_consumed_approval_with_invalid_timestamp_is_flagged(self):
        state = {
            "positions": {},
            "closed_trades": [],
            "pending_approvals": {
                "KRW-XRP": {"status": "consumed", "consumed_at": "not-a-timestamp"}
            },
        }
        integrity = build_paper_run_report(state, [])["account_integrity"]
        self.assertEqual(integrity["status"], "review_required")
        self.assertEqual(
            integrity["unmatched_consumed_approvals"][0]["reason"],
            "missing_or_invalid_consumed_at",
        )


    def test_malformed_loss_history_is_reported_as_unverifiable(self):
        state = {
            "daily_realized_pnl": 0,
            "positions": {},
            "closed_trades": [{"trade_id": "corrupt", "pnl": True}],
        }
        report = build_paper_run_report(state, [])
        self.assertIsNone(report["risk_controls"]["consecutive_losing_lifecycles"])
        self.assertIn("연속 손실 검증 불가/3", report["markdown"])

    def test_boolean_financial_values_are_not_reported_as_numbers(self):
        state = {
            "starting_equity": True,
            "daily_realized_pnl": False,
            "positions": {},
            "closed_trades": [{"trade_id": "bool-pnl", "pnl": True}],
            "equity_snapshots": [{"timestamp": "bad", "equity": True}],
        }
        report = build_paper_run_report(state, [])
        self.assertIsNone(report["latest_marked_equity_krw"])
        self.assertIsNone(report["risk_controls"]["daily_realized_pnl_krw"])
        self.assertIsNone(report["risk_controls"]["daily_loss_remaining_krw"])
        self.assertIsNone(report["realized_pnl_from_exit_ledger_krw"])
        self.assertIn("실현 손익 합계: 검증 불가", report["markdown"])

    def test_missing_closed_trade_pnl_makes_realized_total_unverifiable(self):
        state = {
            "daily_realized_pnl": 0,
            "positions": {},
            "closed_trades": [
                {"trade_id": "known", "pnl": 250},
                {"trade_id": "missing"},
            ],
        }
        report = build_paper_run_report(state, [])
        self.assertIsNone(report["realized_pnl_from_exit_ledger_krw"])
        self.assertIn("실현 손익 합계: 검증 불가", report["markdown"])
        self.assertIsNone(report["risk_controls"]["consecutive_losing_lifecycles"])

    def test_empty_state_is_reported_without_inventing_equity_or_daily_pnl(self):
        report = build_paper_run_report({}, [])
        self.assertIsNone(report["latest_marked_equity_krw"])
        self.assertIsNone(report["latest_return_pct"])
        self.assertIsNone(report["risk_controls"]["daily_realized_pnl_krw"])
        self.assertIsNone(report["risk_controls"]["daily_loss_remaining_krw"])
        self.assertEqual(report["latest_scan"]["records"], 0)
        self.assertEqual(report["open_positions"], [])


if __name__ == "__main__":
    unittest.main()
