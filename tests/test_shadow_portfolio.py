import unittest

from execution import PaperBroker
from shadow_portfolio import (
    create_shadow_accounts, ensure_shadow_accounts, mirror_shadow_entries,
    manage_shadow_accounts, record_shadow_snapshots, shadow_account_summary,
)


class ShadowPortfolioTests(unittest.TestCase):
    def setUp(self):
        self.broker = PaperBroker(fee_rate=0.0005, slippage_rate=0.001)
        self.state = {"shadow_accounts": create_shadow_accounts(1_000_000)}

    def source_position(self):
        return {
            "requested_entry": 100_000,
            "entry": 100_100,
            "initial_budget": 100_000,
            "base_budget": 200_000,
            "opened_at": "2026-12-05T12:00:00+00:00",
            "trade_id": "KRW-BTC|shadow-test",
            "risk_multiplier": 0.5,
        }

    def test_legacy_primary_positions_seed_shadow_baseline_once(self):
        self.state["positions"] = {
            "KRW-RLUSD": {
                "entry": 1378.377,
                "quantity": 145.02563522171366,
                "cost_remaining": 200_000,
                "entry_fee": 100,
                "stop": 1350.80946,
                "target1": 1419.72831,
                "target2": 1461.07962,
                "target1_done": False,
                "opened_at": "2026-12-05T10:58:58+00:00",
                "trade_id": "KRW-RLUSD|legacy",
                "risk_multiplier": 0.5,
            }
        }
        from shadow_portfolio import seed_shadow_accounts_from_primary
        seeded = seed_shadow_accounts_from_primary(self.state)
        self.assertEqual(len(seeded), 2)
        for name in ("dynamic", "fixed"):
            account = self.state["shadow_accounts"][name]
            self.assertEqual(account["cash"], 800_000)
            self.assertEqual(account["positions"]["KRW-RLUSD"]["cost_remaining"], 200_000)
            self.assertTrue(account["positions"]["KRW-RLUSD"]["legacy_seeded"])
        self.assertEqual(seed_shadow_accounts_from_primary(self.state), [])
        self.assertEqual(self.state["shadow_accounts"]["dynamic"]["cash"], 800_000)

    def test_mirror_opens_separate_dynamic_and_fixed_budgets(self):
        mirrored = mirror_shadow_entries(
            self.state, [("KRW-BTC", self.source_position())], self.broker
        )
        accounts = self.state["shadow_accounts"]
        self.assertEqual({row[0] for row in mirrored}, {"dynamic", "fixed"})
        self.assertEqual(accounts["dynamic"]["positions"]["KRW-BTC"]["cost_remaining"], 100_000)
        self.assertEqual(accounts["fixed"]["positions"]["KRW-BTC"]["cost_remaining"], 200_000)
        self.assertEqual(accounts["dynamic"]["cash"], 900_000)
        self.assertEqual(accounts["fixed"]["cash"], 800_000)

    def test_each_shadow_account_manages_its_own_stop_and_records_pnl(self):
        mirror_shadow_entries(self.state, [("KRW-BTC", self.source_position())], self.broker)
        alerts = manage_shadow_accounts(
            self.state, {"KRW-BTC": {"trade_price": 97_000}}, self.broker
        )
        self.assertEqual(len(alerts), 2)
        for name in ("dynamic", "fixed"):
            account = self.state["shadow_accounts"][name]
            self.assertNotIn("KRW-BTC", account["positions"])
            self.assertEqual(len(account["closed_trades"]), 1)
            self.assertEqual(account["closed_trades"][0]["reason"], "손절")

    def test_partial_target_and_final_target_are_grouped_as_one_lifecycle(self):
        mirror_shadow_entries(self.state, [("KRW-BTC", self.source_position())], self.broker)
        manage_shadow_accounts(
            self.state, {"KRW-BTC": {"trade_price": 104_000}}, self.broker
        )
        for name in ("dynamic", "fixed"):
            account = self.state["shadow_accounts"][name]
            self.assertTrue(account["positions"]["KRW-BTC"]["target1_done"])
            self.assertEqual(len(account["closed_trades"]), 1)
        partial_summary = shadow_account_summary(
            self.state, {"KRW-BTC": {"trade_price": 104_000}}, self.broker
        )
        for name in ("dynamic", "fixed"):
            self.assertEqual(partial_summary[name]["closed_lifecycles"], 0)
            self.assertEqual(partial_summary[name]["sample_remaining"], 30)
        manage_shadow_accounts(
            self.state, {"KRW-BTC": {"trade_price": 107_000}}, self.broker
        )
        summary = shadow_account_summary(
            self.state, {"KRW-BTC": {"trade_price": 107_000}}, self.broker
        )
        self.assertEqual(summary["dynamic"]["closed_lifecycles"], 1)
        self.assertEqual(summary["fixed"]["closed_lifecycles"], 1)
        for name in ("dynamic", "fixed"):
            self.assertIn("profit_factor", summary[name])
            self.assertIn("average_win", summary[name])
            self.assertIn("average_loss", summary[name])
            self.assertEqual(summary[name]["wins"] + summary[name]["losses"], 1)
        self.assertEqual(summary["dynamic"]["open_positions"], 0)
        self.assertEqual(summary["fixed"]["open_positions"], 0)

    def test_snapshots_and_summary_track_independent_equity(self):
        mirror_shadow_entries(self.state, [("KRW-BTC", self.source_position())], self.broker)
        record_shadow_snapshots(
            self.state, {"KRW-BTC": {"trade_price": 101_000}}, self.broker
        )
        summary = shadow_account_summary(
            self.state, {"KRW-BTC": {"trade_price": 101_000}}, self.broker
        )
        self.assertEqual(len(self.state["shadow_accounts"]["dynamic"]["equity_snapshots"]), 2)
        self.assertGreater(summary["fixed"]["equity"], summary["dynamic"]["equity"])

    def test_comparison_is_held_until_both_accounts_reach_minimum_sample(self):
        from shadow_portfolio import MIN_COMPARISON_LIFECYCLES, format_shadow_comparison

        summary = shadow_account_summary(self.state, {}, self.broker)
        for name in ("dynamic", "fixed"):
            self.assertEqual(summary[name]["sample_status"], "표본 부족")
            self.assertEqual(summary[name]["sample_remaining"], MIN_COMPARISON_LIFECYCLES)

        report = format_shadow_comparison(self.state, {}, self.broker)
        self.assertTrue(any("비교 판정: 보류" in line for line in report))

    def test_comparison_requires_minimum_sample_in_both_accounts(self):
        from shadow_portfolio import MIN_COMPARISON_LIFECYCLES, format_shadow_comparison

        for name in ("dynamic", "fixed"):
            account = self.state["shadow_accounts"][name]
            account["closed_trades"] = [
                {"trade_id": f"{name}-{index}", "pnl": 100.0}
                for index in range(MIN_COMPARISON_LIFECYCLES)
            ]

        report = format_shadow_comparison(self.state, {}, self.broker)
        self.assertTrue(any("최소 표본 충족" in line for line in report))
        # Meeting the sample threshold is not itself a strategy recommendation.
        self.assertFalse(any("승자" in line for line in report))

    def test_missing_or_invalid_quote_keeps_book_cost_and_flags_unpriced_market(self):
        mirror_shadow_entries(self.state, [("KRW-BTC", self.source_position())], self.broker)
        account = self.state["shadow_accounts"]["dynamic"]
        from shadow_portfolio import _account_mark

        missing = _account_mark(account, {}, self.broker)
        self.assertAlmostEqual(missing["equity"], 1_000_000)
        self.assertEqual(missing["unrealized_pnl"], 0.0)
        self.assertEqual(missing["unpriced_markets"], ["KRW-BTC"])
        summary = shadow_account_summary(self.state, {}, self.broker)
        self.assertEqual(summary["dynamic"]["unpriced_markets"], ["KRW-BTC"])
        from shadow_portfolio import format_shadow_comparison
        report = format_shadow_comparison(self.state, {}, self.broker)
        self.assertTrue(any("시세 확인 불가" in line and "KRW-BTC" in line for line in report))

        invalid = _account_mark(
            account, {"KRW-BTC": {"trade_price": float("nan")}}, self.broker
        )
        self.assertAlmostEqual(invalid["equity"], 1_000_000)
        self.assertEqual(invalid["unpriced_markets"], ["KRW-BTC"])

        valid = _account_mark(
            account, {"KRW-BTC": {"trade_price": 101_000}}, self.broker
        )
        self.assertEqual(valid["unpriced_markets"], [])
        self.assertGreater(valid["unrealized_pnl"], 0)

    def test_shadow_drawdown_persists_after_old_snapshots_are_trimmed(self):
        account = self.state["shadow_accounts"]["dynamic"]
        account["peak_equity"] = 1_000_000
        account["max_drawdown_pct"] = 10.0
        account["equity_snapshots"] = [{"timestamp": "recent", "equity": 950_000}]

        summary = shadow_account_summary(self.state, {}, self.broker)

        self.assertAlmostEqual(summary["dynamic"]["max_drawdown_pct"], 10.0)
