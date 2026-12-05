import unittest

from performance import calculate_metrics, format_metrics, compare_dynamic_vs_fixed_budget


class PerformanceAnalysisTests(unittest.TestCase):
    def test_partial_exits_are_grouped_into_one_position_lifecycle(self):
        state = {
            "starting_equity": 1_000_000,
            "closed_trades": [
                {
                    "market": "KRW-BTC",
                    "strategy": "강한 매집 후보",
                    "trade_id": "btc-position-1",
                    "pnl": 500,
                },
                {
                    "market": "KRW-BTC",
                    "strategy": "강한 매집 후보",
                    "trade_id": "btc-position-1",
                    "pnl": -100,
                },
            ],
            "equity_snapshots": [],
        }

        metrics = calculate_metrics(state, equity_now=1_000_400)

        self.assertEqual(metrics["closed_exit_legs"], 2)
        self.assertEqual(metrics["closed_lifecycles"], 1)
        self.assertEqual(metrics["lifecycle_wins"], 1)
        self.assertEqual(metrics["lifecycle_losses"], 0)
        self.assertEqual(metrics["lifecycle_win_rate_pct"], 100.0)
        self.assertEqual(metrics["wins"], 1)
        self.assertEqual(metrics["losses"], 1)
        lifecycle = metrics["by_strategy_lifecycle"]["강한 매집 후보"]
        self.assertEqual(lifecycle["count"], 1)
        self.assertEqual(lifecycle["pnl"], 400)
        self.assertEqual(lifecycle["review"], "표본 부족")


    def test_open_position_partial_exit_is_not_a_completed_lifecycle(self):
        state = {
            "starting_equity": 1_000_000,
            "positions": {
                "KRW-BTC": {
                    "trade_id": "btc-still-open",
                    "opened_at": "2026-12-05T10:00:00+00:00",
                }
            },
            "closed_trades": [
                {
                    "market": "KRW-BTC",
                    "strategy": "강한 매집 후보",
                    "trade_id": "btc-still-open",
                    "pnl": 500,
                    "reason": "1차 목표 부분매도",
                    "closed_at": "2026-12-05T10:30:00+00:00",
                }
            ],
            "equity_snapshots": [],
        }

        metrics = calculate_metrics(state, equity_now=1_000_500)

        self.assertEqual(metrics["closed_exit_legs"], 1)
        self.assertEqual(metrics["closed_lifecycles"], 0)
        self.assertEqual(metrics["lifecycle_wins"], 0)
        self.assertEqual(metrics["by_strategy_lifecycle"], {})

        # Once the remaining position is closed, its accumulated P&L becomes
        # one completed lifecycle observation.
        state["positions"] = {}
        state["closed_trades"].append({
            "market": "KRW-BTC",
            "strategy": "강한 매집 후보",
            "trade_id": "btc-still-open",
            "pnl": -100,
            "reason": "손절",
            "closed_at": "2026-12-05T11:00:00+00:00",
        })
        completed = calculate_metrics(state, equity_now=1_000_400)
        self.assertEqual(completed["closed_lifecycles"], 1)
        self.assertEqual(completed["lifecycle_wins"], 1)
        self.assertEqual(
            completed["by_strategy_lifecycle"]["강한 매집 후보"]["pnl"], 400
        )

    def test_final_exit_reason_uses_last_leg_not_partial_target(self):
        state = {
            "starting_equity": 1_000_000,
            "closed_trades": [
                {"market": "KRW-BTC", "strategy": "강한 매집 후보", "trade_id": "btc-lifecycle", "pnl": 300, "reason": "1차 목표 부분매도", "closed_at": "2026-12-01T10:00:00+00:00"},
                {"market": "KRW-BTC", "strategy": "강한 매집 후보", "trade_id": "btc-lifecycle", "pnl": -500, "reason": "손절", "closed_at": "2026-12-01T11:00:00+00:00"},
            ],
            "equity_snapshots": [],
        }
        metrics = calculate_metrics(state, equity_now=999_800)
        self.assertEqual(metrics["by_final_exit_reason"]["손절"]["count"], 1)
        self.assertEqual(metrics["by_final_exit_reason"]["손절"]["pnl"], -200)
        self.assertNotIn("1차 목표 부분매도", metrics["by_final_exit_reason"])
        self.assertIn("손절: 1회", format_metrics(metrics))

    def test_strategy_review_requires_twenty_completed_lifecycles(self):
        state = {
            "starting_equity": 1_000_000,
            "closed_trades": [
                {
                    "market": "KRW-ETH",
                    "strategy": "초기 매집 의심 후보",
                    "trade_id": f"eth-position-{i}",
                    "pnl": -100,
                }
                for i in range(19)
            ],
            "equity_snapshots": [],
        }

        metrics = calculate_metrics(state, equity_now=998_100)
        row = metrics["by_strategy_lifecycle"]["초기 매집 의심 후보"]

        self.assertEqual(row["count"], 19)
        self.assertEqual(row["review"], "표본 부족")

    def test_strategy_review_flags_twenty_losing_lifecycles(self):
        state = {
            "starting_equity": 1_000_000,
            "closed_trades": [
                {
                    "market": "KRW-ETH",
                    "strategy": "초기 매집 의심 후보",
                    "trade_id": f"eth-position-{i}",
                    "pnl": -100,
                }
                for i in range(20)
            ],
            "equity_snapshots": [],
        }

        metrics = calculate_metrics(state, equity_now=998_000)
        row = metrics["by_strategy_lifecycle"]["초기 매집 의심 후보"]

        self.assertEqual(row["count"], 20)
        self.assertEqual(row["review"], "검토 권고")
        self.assertEqual(metrics["lifecycle_losses"], 20)
        self.assertEqual(metrics["lifecycle_win_rate_pct"], 0.0)
        report = format_metrics(metrics)
        self.assertIn("포지션 단위 평가", report)
        self.assertIn("포지션 단위 승률: 0.0%", report)



    def test_post_stop_reentry_stats_measure_next_completed_same_market_lifecycle(self):
        state = {
            'starting_equity': 1_000_000,
            'closed_trades': [
                {'market': 'KRW-BTC', 'strategy': '매집', 'trade_id': 'btc-1', 'pnl': -200, 'reason': '손절', 'opened_at': '2026-12-01T09:00:00+00:00', 'closed_at': '2026-12-01T10:00:00+00:00'},
                {'market': 'KRW-BTC', 'strategy': '매집', 'trade_id': 'btc-2', 'pnl': 350, 'reason': '목표', 'opened_at': '2026-12-01T10:30:00+00:00', 'closed_at': '2026-12-01T11:30:00+00:00'},
                {'market': 'KRW-ETH', 'strategy': '매집', 'trade_id': 'eth-1', 'pnl': -100, 'reason': '손절', 'opened_at': '2026-12-01T09:00:00+00:00', 'closed_at': '2026-12-01T10:00:00+00:00'},
                {'market': 'KRW-ETH', 'strategy': '매집', 'trade_id': 'eth-2', 'pnl': -50, 'reason': '손절', 'opened_at': '2026-12-01T10:15:00+00:00', 'closed_at': '2026-12-01T11:00:00+00:00'},
                {'market': 'KRW-XRP', 'strategy': '매집', 'trade_id': 'xrp-1', 'pnl': -70, 'reason': '손절', 'closed_at': '2026-12-01T10:00:00+00:00'},
                {'market': 'KRW-XRP', 'strategy': '매집', 'trade_id': 'xrp-2', 'pnl': 90, 'reason': '목표', 'opened_at': '2026-12-01T10:30:00+00:00', 'closed_at': '2026-12-01T11:00:00+00:00'},
            ],
            'equity_snapshots': [],
        }
        metrics = calculate_metrics(state, equity_now=1_000_020)
        row = metrics['post_stop_reentries']
        self.assertEqual(row['count'], 2)
        self.assertEqual(row['wins'], 1)
        self.assertEqual(row['pnl'], 300)
        self.assertEqual(row['average_pnl'], 150)
        self.assertEqual(row['win_rate_pct'], 50)
        self.assertIn('재진입 2회', format_metrics(metrics))

    def test_weak_post_stop_reentry_history_creates_warning_without_blocking_signal(self):
        from performance import post_stop_reentry_warning
        metrics = {"post_stop_reentries_by_market": {"KRW-BTC": {"count": 3, "wins": 0, "pnl": -450, "average_pnl": -150, "win_rate_pct": 0}}}
        warning = post_stop_reentry_warning(metrics, "KRW-BTC")
        self.assertIn("재검토 권고", warning)
        self.assertIsNone(post_stop_reentry_warning(metrics, "KRW-ETH"))
        small_sample = {"post_stop_reentries_by_market": {"KRW-BTC": {"count": 2, "wins": 0, "pnl": -200, "average_pnl": -100, "win_rate_pct": 0}}}
        self.assertIsNone(post_stop_reentry_warning(small_sample, "KRW-BTC"))

    def test_dynamic_vs_fixed_budget_comparison_normalizes_same_trade_results(self):
        state = {
            "starting_equity": 1_000_000,
            "closed_trades": [
                {"trade_id": "btc-1", "opened_at": "2026-12-01T09:00:00+00:00", "pnl": -5_000, "risk_multiplier": 0.5},
                {"trade_id": "eth-2", "opened_at": "2026-12-01T10:00:00+00:00", "pnl": 3_000, "risk_multiplier": 0.75},
            ],
        }
        result = compare_dynamic_vs_fixed_budget(state)
        self.assertEqual(result["lifecycles"], 2)
        self.assertAlmostEqual(result["dynamic_pnl"], -2_000)
        self.assertAlmostEqual(result["fixed_budget_estimated_pnl"], -6_000)
        self.assertEqual(result["starting_equity"], 1_000_000)

    def test_dynamic_vs_fixed_budget_excludes_legacy_and_mixed_multiplier_lifecycles(self):
        state = {"closed_trades": [
            {"trade_id": "legacy", "pnl": -100},
            {"trade_id": "mixed", "pnl": -100, "risk_multiplier": 0.5},
            {"trade_id": "mixed", "pnl": -100, "risk_multiplier": 0.75},
            {"trade_id": "valid", "pnl": 100, "risk_multiplier": 1.0},
        ]}
        result = compare_dynamic_vs_fixed_budget(state)
        self.assertEqual(result["lifecycles"], 1)
        self.assertEqual(result["dynamic_pnl"], 100)
        self.assertEqual(result["fixed_budget_estimated_pnl"], 100)

    def test_dynamic_vs_fixed_budget_excludes_open_partial_lifecycle(self):
        state = {
            "positions": {
                "KRW-BTC": {"trade_id": "btc-open", "opened_at": "2026-12-01T09:00:00+00:00"}
            },
            "closed_trades": [
                {"trade_id": "btc-open", "opened_at": "2026-12-01T09:00:00+00:00",
                 "pnl": 500, "risk_multiplier": 0.5},
                {"trade_id": "eth-closed", "opened_at": "2026-12-01T10:00:00+00:00",
                 "pnl": 100, "risk_multiplier": 1.0},
            ],
        }
        result = compare_dynamic_vs_fixed_budget(state)
        self.assertEqual(result["lifecycles"], 1)
        self.assertEqual(result["dynamic_pnl"], 100)
        self.assertEqual(result["fixed_budget_estimated_pnl"], 100)

    def test_market_lifecycle_stats_group_partial_exits(self):
        state = {
            "starting_equity": 1_000_000,
            "closed_trades": [
                {"market": "KRW-BTC", "strategy": "매집", "trade_id": "btc-1", "pnl": 250, "reason": "1차 목표 부분매도", "closed_at": "2026-12-01T10:00:00+00:00"},
                {"market": "KRW-BTC", "strategy": "매집", "trade_id": "btc-1", "pnl": -50, "reason": "손절", "closed_at": "2026-12-01T11:00:00+00:00"},
                {"market": "KRW-ETH", "strategy": "매집", "trade_id": "eth-1", "pnl": -100, "reason": "손절", "closed_at": "2026-12-01T12:00:00+00:00"},
            ],
            "equity_snapshots": [],
        }
        metrics = calculate_metrics(state, equity_now=1_000_100)
        btc = metrics["by_market_lifecycle"]["KRW-BTC"]
        eth = metrics["by_market_lifecycle"]["KRW-ETH"]
        self.assertEqual(btc["count"], 1)
        self.assertEqual(btc["pnl"], 200)
        self.assertEqual(btc["wins"], 1)
        self.assertEqual(eth["count"], 1)
        self.assertEqual(eth["pnl"], -100)
        self.assertIn("종목별 포지션 단위 평가", format_metrics(metrics))
        self.assertIn("KRW-BTC: 1회", format_metrics(metrics))


    def test_drawdown_survives_snapshot_rotation(self):
        from performance import record_equity_snapshot

        state = {"starting_equity": 1_000_000, "equity_snapshots": []}
        record_equity_snapshot(
            state, {"equity": 1_000_000, "unrealized_pnl": 0}, "peak", max_points=2
        )
        record_equity_snapshot(
            state, {"equity": 900_000, "unrealized_pnl": -100_000}, "trough", max_points=2
        )
        record_equity_snapshot(
            state, {"equity": 950_000, "unrealized_pnl": -50_000}, "recovery", max_points=2
        )

        self.assertEqual(len(state["equity_snapshots"]), 2)
        self.assertEqual(state["peak_equity"], 1_000_000)
        self.assertAlmostEqual(state["max_drawdown_pct"], 10.0)
        metrics = calculate_metrics(state, equity_now=950_000)
        self.assertAlmostEqual(metrics["max_drawdown_pct"], 10.0)


if __name__ == "__main__":
    unittest.main()
