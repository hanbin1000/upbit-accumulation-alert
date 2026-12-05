import unittest
from datetime import datetime, timezone

from periodic_reports import collect_periodic_reports


class PeriodicReportTests(unittest.TestCase):
    def test_first_run_initializes_periods_without_retroactive_report(self):
        state = {"closed_trades": []}
        reports = collect_periodic_reports(
            state, datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(reports, [])
        self.assertEqual(state["report_periods"], {
            "week_start": "2026-11-30",
            "month": "2026-12",
        })

    def test_weekly_report_groups_partial_exits_into_one_lifecycle(self):
        state = {
            "report_periods": {"week_start": "2026-11-23", "month": "2026-11"},
            "closed_trades": [
                {"trade_id": "p1", "pnl": 300, "closed_at": "2026-11-24T10:00:00+09:00"},
                {"trade_id": "p1", "pnl": -100, "closed_at": "2026-11-25T10:00:00+09:00"},
                {"trade_id": "p2", "pnl": -50, "closed_at": "2026-11-26T10:00:00+09:00"},
            ],
        }
        reports = collect_periodic_reports(
            state, datetime(2026, 12, 1, 1, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(len(reports), 2)
        weekly = reports[0]
        self.assertIn("청산 기록: 3건 · 포지션 종료: 2회", weekly)
        self.assertIn("포지션 승률: 50.0% (1승/1패)", weekly)
        self.assertIn("실현 손익: +150원", weekly)
        self.assertEqual(state["report_periods"]["week_start"], "2026-11-30")
        self.assertEqual(state["report_periods"]["month"], "2026-12")

    def test_period_change_does_not_repeat_reports(self):
        state = {
            "report_periods": {"week_start": "2026-11-30", "month": "2026-12"},
            "closed_trades": [],
        }
        now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(collect_periodic_reports(state, now), [])
        self.assertEqual(collect_periodic_reports(state, now), [])


if __name__ == "__main__":
    unittest.main()
