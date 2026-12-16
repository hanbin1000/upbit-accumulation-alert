import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
import main
from ai_advisor import Opinion
from ai_advisor import advise
from execution import PaperBroker, UpbitLiveBroker, execution_mode
from risk_gate import approve_entry, count_consecutive_losing_lifecycles


class SafetyTests(unittest.TestCase):
    def test_live_is_always_locked(self):
        self.assertEqual(execution_mode(), "PAPER")
        with self.assertRaises(RuntimeError):
            UpbitLiveBroker()

    def test_risk_gate_rejects_weak_signal(self):
        c = {"market": "KRW-BTC", "entry_score": 60, "pattern": 50}
        result = approve_entry(c, 500000, {}, 0)
        self.assertFalse(result["approved"])
        self.assertEqual(result["budget"], 0)

    def test_v3_entry_thresholds_are_explicitly_enforced(self):
        passing = {"market": "KRW-BTC", "entry_score": 80, "pattern": 60}
        failing = {"market": "KRW-ETH", "entry_score": 79, "pattern": 60}
        self.assertEqual(main.RISK_LIMITS.min_entry_score, 80)
        self.assertEqual(main.RISK_LIMITS.min_pattern_score, 60)
        self.assertTrue(
            approve_entry(passing, 500000, {}, 0, limits=main.RISK_LIMITS)["approved"]
        )
        self.assertFalse(
            approve_entry(failing, 500000, {}, 0, limits=main.RISK_LIMITS)["approved"]
        )

    def test_daily_loss_stops_new_entries(self):
        c = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        self.assertFalse(approve_entry(c, 500000, {}, -30000)["approved"])

    def test_paper_fill_includes_costs(self):
        fill = PaperBroker().buy("KRW-BTC", 100, 10000)
        self.assertEqual(fill["mode"], "PAPER")
        self.assertGreater(fill["fill_price"], 100)
        self.assertGreater(fill["fee"], 0)

    def test_buy_quantity_and_fee_reconcile_to_budget(self):
        broker = PaperBroker(fee_rate=0.0005, slippage_rate=0.001)
        budget = 200000
        fill = broker.buy("KRW-BTC", 100, budget)
        self.assertAlmostEqual(fill["quantity"] * fill["fill_price"] + fill["fee"], budget, places=6)
        self.assertEqual(fill["spent"], budget)

    def test_paper_sell_deducts_slippage_and_fee(self):
        broker = PaperBroker(fee_rate=0.0005, slippage_rate=0.001)
        fill = broker.sell("KRW-BTC", 100, 10)
        self.assertEqual(fill["mode"], "PAPER")
        self.assertLess(fill["fill_price"], 100)
        self.assertGreater(fill["fee"], 0)
        self.assertAlmostEqual(fill["received"], fill["fill_price"] * 10 - fill["fee"])
        self.assertLess(fill["received"], 1000)

    def test_round_trip_has_realistic_negative_cost(self):
        broker = PaperBroker(fee_rate=0.0005, slippage_rate=0.001)
        buy = broker.buy("KRW-BTC", 100, 10000)
        sell = broker.sell("KRW-BTC", 100, buy["quantity"])
        self.assertLess(sell["received"], buy["spent"])

    def test_risk_gate_caps_position_budget(self):
        c = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        result = approve_entry(c, 125000, {}, 0)
        self.assertTrue(result["approved"])
        self.assertEqual(result["budget"], 125000)

    def test_risk_gate_rejects_cash_below_minimum_order(self):
        c = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        result = approve_entry(c, 4999, {}, 0)
        self.assertFalse(result["approved"])
        self.assertEqual(result["budget"], 0)

    def test_advisor_wait_prevents_paper_buy(self):
        state = main.empty_state()
        candidate = {"market": "KRW-BTC", "price": 100, "stop": 98, "target1": 103,
                     "target2": 106, "ratio": 2.2, "change": 1.2,
                     "pattern": 90, "entry_score": 95, "category": "강한 매집 후보"}
        groups = {"강한 매집 후보": [candidate], "초기 매집 의심 후보": [],
                  "거래량 급증 후보": []}
        wait = Opinion("WAIT", 55, [], ["확신 부족"])
        with patch.object(main, "advise", return_value=wait):
            opened = main.open_paper_positions(state, groups)
        self.assertEqual(opened, [])
        self.assertEqual(state["positions"], {})

    def test_paper_buy_risk_levels_use_slippage_adjusted_fill(self):
        state = main.empty_state()
        candidate = {"market": "KRW-BTC", "price": 100, "stop": 98, "target1": 103,
                     "target2": 106, "ratio": 2.2, "change": 1.2,
                     "pattern": 90, "entry_score": 95, "category": "강한 매집 후보"}
        groups = {"강한 매집 후보": [candidate], "초기 매집 의심 후보": [],
                  "거래량 급증 후보": []}
        buy = Opinion("BUY", 90, ["테스트"], [])
        # Simulate a callback that has already passed the private-chat,
        # nonce and expiry checks. The scanner must still revalidate the signal.
        state["pending_approvals"]["KRW-BTC"] = {
            "status": "approved",
            "expires_at": (main.now_utc() + timedelta(minutes=5)).isoformat(),
            "candidate": {"price": 100, "budget": 200000},
        }
        # A successful simulated entry persists state. Keep this unit test's
        # persistence inside a temporary directory so test fixtures can never
        # overwrite the scheduled scanner's durable paper account.
        with tempfile.TemporaryDirectory() as directory:
            test_state_file = str(Path(directory) / "paper_state_v3.json")
            with patch.object(main, "STATE_FILE", test_state_file):
                with patch.object(main, "advise", return_value=buy):
                    with patch.object(main, "TOKEN", "test-token"):
                        with patch.object(main, "CHAT_ID", "123"):
                            opened = main.open_paper_positions(state, groups)
        self.assertEqual(len(opened), 1)
        position = state["positions"]["KRW-BTC"]
        self.assertAlmostEqual(position["stop"], position["entry"] * 0.98)
        self.assertAlmostEqual(position["target1"], position["entry"] * 1.03)

    def test_buy_is_blocked_without_telegram_approval(self):
        state = main.empty_state()
        candidate = {"market": "KRW-BTC", "price": 100, "stop": 98, "target1": 103,
                     "target2": 106, "ratio": 2.2, "change": 1.2,
                     "pattern": 90, "entry_score": 95, "category": "강한 매집 후보"}
        groups = {"강한 매집 후보": [candidate], "초기 매집 의심 후보": [],
                  "거래량 급증 후보": []}
        buy = Opinion("BUY", 90, ["테스트"], [])
        with patch.object(main, "advise", return_value=buy):
            with patch.object(main, "TOKEN", ""):
                with patch.object(main, "CHAT_ID", ""):
                    opened = main.open_paper_positions(state, groups)
        self.assertEqual(opened, [])
        self.assertEqual(state["positions"], {})
        self.assertEqual(state["cash"], main.STARTING_CASH)

    def test_all_candidates_receive_advisor_opinion_when_account_is_full(self):
        state = main.empty_state()
        state["positions"] = {
            f"KRW-TEST{i}": {"entry": 1, "quantity": 1, "cost_remaining": 1}
            for i in range(main.MAX_POSITIONS)
        }
        candidates = [
            {"market": f"KRW-COIN{i}", "entry_score": 95 - i, "pattern": 90 - i}
            for i in range(3)
        ]
        groups = {
            "강한 매집 후보": candidates,
            "초기 매집 의심 후보": [],
            "거래량 급증 후보": [],
        }
        opinion = Opinion("WAIT", 60, [], ["계좌 보유 한도"])
        with patch.object(main, "advise", return_value=opinion) as advisor:
            opened = main.open_paper_positions(state, groups)
        self.assertEqual(opened, [])
        self.assertEqual(advisor.call_count, 3)
        self.assertTrue(all(item.get("opinion") is opinion for item in candidates))


    def test_prior_day_open_position_loss_is_not_misclassified_as_today(self):
        today = main.datetime.now(main.KST).date().isoformat()
        state = {
            "daily_pnl_date": today,
            "daily_realized_pnl": 0.0,
            "cash": 800000,
            "positions": {
                "KRW-OLD": {"entry": 100, "quantity": 1000, "cost_remaining": 100000}
            },
        }
        # The carried position was already down before today's baseline was recorded.
        start_mark = main.mark_to_market(
            state, {"KRW-OLD": {"trade_price": 60}}, main.PAPER_BROKER
        )
        state["daily_start_equity"] = start_mark["equity"]
        daily_pnl = main.daily_pnl_including_open_positions(
            state, {"KRW-OLD": {"trade_price": 60}}
        )
        self.assertEqual(daily_pnl, 0.0)

    def test_unpriced_open_position_blocks_new_entries(self):
        today = main.datetime.now(main.KST).date().isoformat()
        state = {
            "daily_pnl_date": today,
            "daily_realized_pnl": 0.0,
            "daily_start_equity": 1_000_000.0,
            "cash": 800_000.0,
            "positions": {
                "KRW-OLD": {
                    "entry": 100.0,
                    "quantity": 2_000.0,
                    "cost_remaining": 200_000.0,
                }
            },
        }
        daily_pnl = main.daily_pnl_including_open_positions(state, {})
        self.assertEqual(daily_pnl, float("-inf"))
        candidate = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        gate = approve_entry(candidate, 800_000, {}, daily_pnl, limits=main.RISK_LIMITS)
        self.assertFalse(gate["approved"])
        self.assertEqual(gate["budget"], 0)
        self.assertIn("일일 손익 데이터 오류", gate["reasons"])

    def test_intraday_open_position_drawdown_counts_toward_daily_loss_limit(self):
        today = main.datetime.now(main.KST).date().isoformat()
        state = {
            "daily_pnl_date": today,
            "daily_realized_pnl": 0.0,
            "cash": 800000,
            "positions": {
                "KRW-OLD": {"entry": 100, "quantity": 1000, "cost_remaining": 100000}
            },
        }
        start_mark = main.mark_to_market(
            state, {"KRW-OLD": {"trade_price": 100}}, main.PAPER_BROKER
        )
        state["daily_start_equity"] = start_mark["equity"]
        daily_pnl = main.daily_pnl_including_open_positions(
            state, {"KRW-OLD": {"trade_price": 60}}
        )
        self.assertLess(daily_pnl, -30000)
        candidate = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        gate = approve_entry(candidate, 500000, {}, daily_pnl, limits=main.RISK_LIMITS)
        self.assertFalse(gate["approved"])
        self.assertIn("일일 손실 한도 도달", gate["reasons"])

    def test_daily_equity_baseline_resets_and_preserves_todays_realized_loss(self):
        state = {
            "daily_pnl_date": "2000-01-01",
            "daily_realized_pnl": -50000.0,
            "daily_start_equity": 900000.0,
            "cash": 970000.0,
            "positions": {},
            "closed_trades": [],
        }
        main.ensure_daily_equity_baseline(state, {})
        today = main.datetime.now(main.KST).date().isoformat()
        self.assertEqual(state["daily_pnl_date"], today)
        self.assertEqual(state["daily_realized_pnl"], 0.0)
        self.assertEqual(state["daily_start_equity"], 970000.0)

    def test_today_realized_loss_still_blocks_new_entries(self):
        today = main.datetime.now(main.KST).date().isoformat()
        state = {
            "daily_pnl_date": today,
            "daily_realized_pnl": -30000.0,
            "positions": {},
        }
        daily_pnl = main.daily_pnl_including_open_positions(state, {})
        candidate = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        result = approve_entry(candidate, 500000, {}, daily_pnl, limits=main.RISK_LIMITS)
        self.assertFalse(result["approved"])
        self.assertIn("일일 손실 한도 도달", result["reasons"])

    def test_market_breadth_uses_liquid_krw_tickers(self):
        tickers = [
            {"market": "KRW-BTC", "acc_trade_price_24h": 100, "signed_change_rate": 0.02},
            {"market": "KRW-ETH", "acc_trade_price_24h": 90, "signed_change_rate": -0.01},
        ]
        self.assertAlmostEqual(main.calculate_market_change(tickers), 0.5)

    def test_orderbook_spread_is_calculated_from_best_prices(self):
        book = {"orderbook_units": [{"bid_price": 99.0, "ask_price": 101.0}]}
        self.assertAlmostEqual(main.calculate_spread_pct(book), 2.0)

    def test_invalid_orderbook_spread_fails_closed(self):
        with self.assertRaises(ValueError):
            main.calculate_spread_pct({"orderbook_units": []})

    def test_advisor_rejects_wide_spread_and_weak_market(self):
        candidate = {"pattern": 90, "entry_score": 95, "ratio": 2.5, "change": 1.0}
        self.assertEqual(advise(candidate, {"spread_pct": 1.2, "market_change_pct": 1}).action, "REJECT")
        self.assertEqual(advise(candidate, {"spread_pct": 0.2, "market_change_pct": -4.5}).action, "REJECT")

    def test_missing_market_context_cannot_trigger_buy(self):
        candidate = {"pattern": 90, "entry_score": 95, "ratio": 2.5, "change": 1.0}
        context = {"spread_pct": 99.0, "market_change_pct": -99.0}
        self.assertNotEqual(advise(candidate, context).action, "BUY")


    def test_performance_metrics_win_rate_profit_factor_and_net(self):
        from performance import calculate_metrics
        state = {
            "starting_equity": 1000,
            "closed_trades": [
                {"market": "KRW-BTC", "pnl": 20},
                {"market": "KRW-BTC", "pnl": -10},
                {"market": "KRW-ETH", "pnl": 5},
            ],
            "equity_snapshots": [],
        }
        metrics = calculate_metrics(state, 1015)
        self.assertAlmostEqual(metrics["win_rate_pct"], 200 / 3)
        self.assertAlmostEqual(metrics["profit_factor"], 2.5)
        self.assertEqual(metrics["net_realized"], 15)
        self.assertEqual(metrics["closed_exit_legs"], 3)
        self.assertAlmostEqual(metrics["total_return_pct"], 1.5)

    def test_performance_metrics_max_drawdown_uses_equity_snapshots(self):
        from performance import calculate_metrics
        state = {
            "starting_equity": 1000,
            "closed_trades": [],
            "equity_snapshots": [
                {"equity": 1000}, {"equity": 1200}, {"equity": 900}
            ],
        }
        metrics = calculate_metrics(state, 900)
        self.assertAlmostEqual(metrics["max_drawdown_pct"], 25.0)

    def test_mark_to_market_includes_estimated_exit_costs(self):
        from performance import mark_to_market
        state = {
            "cash": 80000,
            "positions": {
                "KRW-BTC": {"entry": 100, "quantity": 100, "cost_remaining": 10000}
            },
        }
        mark = mark_to_market(state, {"KRW-BTC": {"trade_price": 110}}, PaperBroker())
        self.assertLess(mark["position_value"], 11000)
        self.assertEqual(mark["equity"], 80000 + mark["position_value"])
        self.assertGreater(mark["unrealized_pnl"], 0)

    def test_record_equity_snapshot_is_bounded(self):
        from performance import record_equity_snapshot
        state = {"equity_snapshots": [{"equity": 1}, {"equity": 2}]}
        record_equity_snapshot(state, {"equity": 3, "unrealized_pnl": 0}, "now", max_points=2)
        self.assertEqual([x["equity"] for x in state["equity_snapshots"]], [2, 3])


    def test_performance_breakdown_by_market_and_strategy(self):
        from performance import calculate_metrics
        state = {
            "starting_equity": 1000,
            "closed_trades": [
                {"market": "KRW-BTC", "strategy": "강한 매집 후보", "pnl": 20},
                {"market": "KRW-BTC", "strategy": "강한 매집 후보", "pnl": -5},
                {"market": "KRW-ETH", "strategy": "초기 매집 의심 후보", "pnl": 10},
            ],
            "equity_snapshots": [],
        }
        metrics = calculate_metrics(state, 1025)
        self.assertEqual(metrics["by_market"]["KRW-BTC"]["count"], 2)
        self.assertEqual(metrics["by_market"]["KRW-BTC"]["pnl"], 15)
        self.assertEqual(metrics["by_strategy"]["강한 매집 후보"]["count"], 2)
        self.assertEqual(metrics["by_strategy"]["초기 매집 의심 후보"]["wins"], 1)

    def test_close_record_keeps_strategy_tag(self):
        state = main.empty_state()
        position = {
            "entry": 100, "quantity": 10, "cost_remaining": 1000,
            "strategy": "강한 매집 후보",
        }
        main.record_close(state, "KRW-BTC", position, 110, "테스트 청산")
        self.assertEqual(state["closed_trades"][-1]["strategy"], "강한 매집 후보")

    def test_advisor_returns_valid_action(self):
        c = {"pattern": 80, "entry_score": 90, "ratio": 2.2, "change": 1.2}
        self.assertIn(advise(c).action, ("BUY", "WAIT", "REJECT"))


    def test_partial_exits_are_grouped_into_one_position_lifecycle(self):
        from performance import calculate_metrics
        state = {
            "starting_equity": 1000,
            "closed_trades": [
                {"market": "KRW-BTC", "strategy": "강한 매집 후보", "trade_id": "btc-1", "pnl": 10},
                {"market": "KRW-BTC", "strategy": "강한 매집 후보", "trade_id": "btc-1", "pnl": -3},
                {"market": "KRW-ETH", "strategy": "초기 매집 의심 후보", "trade_id": "eth-1", "pnl": -5},
            ],
            "equity_snapshots": [],
        }
        metrics = calculate_metrics(state, 1002)
        self.assertEqual(metrics["closed_exit_legs"], 3)
        self.assertEqual(metrics["closed_lifecycles"], 2)
        self.assertEqual(metrics["by_strategy_lifecycle"]["강한 매집 후보"]["count"], 1)
        self.assertEqual(metrics["by_strategy_lifecycle"]["강한 매집 후보"]["pnl"], 7)
        self.assertEqual(metrics["by_strategy_lifecycle"]["강한 매집 후보"]["review"], "표본 부족")

    def test_strategy_review_requires_twenty_completed_positions(self):
        from performance import calculate_metrics
        records = [
            {"market": "KRW-BTC", "strategy": "강한 매집 후보", "trade_id": f"btc-{i}", "pnl": -1}
            for i in range(20)
        ]
        metrics = calculate_metrics({"starting_equity": 1000, "closed_trades": records, "equity_snapshots": []}, 980)
        row = metrics["by_strategy_lifecycle"]["강한 매집 후보"]
        self.assertEqual(row["count"], 20)
        self.assertEqual(row["review"], "검토 권고")

    def test_market_context_skips_breadth_calculation_when_no_candidates(self):
        groups = {
            "강한 매집 후보": [],
            "초기 매집 의심 후보": [],
            "거래량 급증 후보": [],
        }
        self.assertEqual(main.fetch_market_context(groups, []), {})

    def test_invalid_market_breadth_fails_closed_for_candidates(self):
        groups = {
            "강한 매집 후보": [{"market": "KRW-BTC"}],
            "초기 매집 의심 후보": [],
            "거래량 급증 후보": [],
        }
        with patch.object(main, "api", return_value=[]):
            context = main.fetch_market_context(groups, [])
        self.assertEqual(context["KRW-BTC"]["market_change_pct"], -99.0)
        self.assertEqual(context["KRW-BTC"]["spread_pct"], 99.0)


    def test_daily_loss_ledger_survives_rolling_exit_history_limit(self):
        today = main.datetime.now(main.KST).date().isoformat()
        state = {
            "daily_pnl_date": today,
            "daily_realized_pnl": -35000.0,
            "closed_trades": [{"pnl": 0.0}] * 200,
            "positions": {},
        }
        daily_pnl = main.daily_pnl_including_open_positions(state, {})
        self.assertEqual(daily_pnl, -35000.0)
        candidate = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        gate = approve_entry(candidate, 500000, {}, daily_pnl, limits=main.RISK_LIMITS)
        self.assertFalse(gate["approved"])
        self.assertIn("일일 손실 한도 도달", gate["reasons"])

    def test_record_close_updates_durable_daily_realized_pnl(self):
        state = main.empty_state()
        position = {
            "entry": 100, "quantity": 10, "cost_remaining": 1000,
            "strategy": "강한 매집 후보",
        }
        main.record_close(state, "KRW-BTC", position, 90, "테스트 손절")
        self.assertAlmostEqual(
            state["daily_realized_pnl"],
            state["closed_trades"][-1]["pnl"],
        )



    def test_partial_exit_updates_daily_realized_pnl_ledger(self):
        state = main.empty_state()
        state["positions"]["KRW-BTC"] = {
            "entry": 100.0,
            "quantity": 10.0,
            "cost_remaining": 1000.0,
            "stop": 98.0,
            "target1": 103.0,
            "target2": 106.0,
            "target1_done": False,
            "strategy": "강한 매집 후보",
            "trade_id": "btc-partial-test",
            "opened_at": main.now_utc().isoformat(),
        }
        main.manage_positions(state, {"KRW-BTC": {"trade_price": 104.0}})
        self.assertTrue(state["positions"]["KRW-BTC"]["target1_done"])
        self.assertEqual(len(state["closed_trades"]), 1)
        self.assertAlmostEqual(
            state["daily_realized_pnl"],
            state["closed_trades"][0]["pnl"],
        )
        self.assertEqual(state["positions"]["KRW-BTC"]["quantity"], 5.0)
        self.assertEqual(state["positions"]["KRW-BTC"]["cost_remaining"], 500.0)



    def test_daily_loss_ledger_resets_on_new_korean_calendar_day(self):
        state = {
            "daily_pnl_date": "2000-01-01",
            "daily_realized_pnl": -50000.0,
            "closed_trades": [],
            "positions": {},
        }
        result = main.daily_pnl_including_open_positions(state, {})
        today = main.datetime.now(main.KST).date().isoformat()
        self.assertEqual(result, 0.0)
        self.assertEqual(state["daily_pnl_date"], today)
        self.assertEqual(state["daily_realized_pnl"], 0.0)



    def test_legacy_account_migrates_todays_realized_pnl(self):
        import json
        import tempfile
        from pathlib import Path

        today = main.datetime.now(main.KST).date().isoformat()
        legacy_state = {
            "cash": 990000,
            "positions": {},
            "closed_trades": [
                {
                    "pnl": -10000.0,
                    "closed_at": main.datetime.now(main.KST).isoformat(),
                }
            ],
            "cooldowns": {},
            "realized_pnl": -10000.0,
            "starting_equity": 1000000,
            "equity_snapshots": [],
        }
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "legacy_state.json"
            state_path.write_text(json.dumps(legacy_state), encoding="utf-8")
            with patch.object(main, "STATE_FILE", str(state_path)):
                migrated = main.load_state()

        self.assertEqual(migrated["daily_pnl_date"], today)
        self.assertEqual(migrated["daily_realized_pnl"], -10000.0)



    def test_fiat_pegged_stablecoin_markets_are_excluded_from_entries(self):
        for market in (
            "KRW-USDT", "KRW-USDC", "KRW-RLUSD", "KRW-PYUSD",
            "KRW-USDG", "KRW-EURC", "KRW-JPYC", "KRW-DAI",
            "KRW-TUSD", "KRW-FDUSD", "KRW-USDE",
        ):
            self.assertFalse(main.is_candidate_market(market), market)
        self.assertTrue(main.is_candidate_market("KRW-BTC"))



    def test_telegram_report_discloses_stablecoin_exclusion(self):
        groups = {
            "강한 매집 후보": [],
            "초기 매집 의심 후보": [],
            "거래량 급증 후보": [],
        }
        message = main.build_message(groups, [], [], main.empty_state(), {})
        self.assertIn(
            f"검색 제외: 스테이블코인 {len(main.EXCLUDED_MARKETS)}종",
            message,
        )



    def test_stablecoin_pairs_do_not_distort_market_breadth_proxy(self):
        tickers = [
            {"market": "KRW-RLUSD", "acc_trade_price_24h": 1000, "signed_change_rate": 0.0},
            {"market": "KRW-BTC", "acc_trade_price_24h": 100, "signed_change_rate": 0.02},
            {"market": "KRW-ETH", "acc_trade_price_24h": 90, "signed_change_rate": -0.01},
        ]
        self.assertAlmostEqual(main.calculate_market_change(tickers), 0.5)



    def test_three_consecutive_losing_lifecycles_block_new_entries(self):
        candidate = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        self.assertFalse(approve_entry(candidate, 500000, {}, 0, consecutive_losses=3)["approved"])
        self.assertTrue(approve_entry(candidate, 500000, {}, 0, consecutive_losses=2)["approved"])

    def test_scanner_blocks_buy_after_three_consecutive_losing_lifecycles(self):
        state = main.empty_state()
        state["closed_trades"] = [
            {"trade_id": "loss-1", "pnl": -1000.0},
            {"trade_id": "loss-2", "pnl": -1200.0},
            {"trade_id": "loss-3", "pnl": -800.0},
        ]
        candidate = {
            "market": "KRW-BTC", "price": 100.0, "stop": 98.0,
            "target1": 103.0, "target2": 106.0, "ratio": 2.2,
            "change": 1.2, "pattern": 90, "entry_score": 95,
            "category": "강한 매집 후보",
        }
        groups = {
            "강한 매집 후보": [candidate],
            "초기 매집 의심 후보": [],
            "거래량 급증 후보": [],
        }
        buy = Opinion("BUY", 95, ["통합 테스트"], [])
        with patch.object(main, "advise", return_value=buy):
            with patch("builtins.print") as output:
                opened = main.open_paper_positions(
                    state, groups, dynamic_risk_profile={"level": "정상", "multiplier": 1.0}
                )

        self.assertEqual(opened, [])
        self.assertEqual(state["positions"], {})
        self.assertEqual(state["cash"], main.STARTING_CASH)
        printed = " ".join(str(call.args[0]) for call in output.call_args_list if call.args)
        self.assertIn("RISK_REJECT KRW-BTC", printed)
        self.assertIn("연속 손실 한도 도달", printed)

    def test_loss_streak_counts_lifecycles_not_partial_exit_legs(self):
        trades = [
            {"trade_id": "a", "pnl": 10},
            {"trade_id": "b", "pnl": -2},
            {"trade_id": "b", "pnl": -3},
            {"trade_id": "c", "pnl": -4},
        ]
        self.assertEqual(count_consecutive_losing_lifecycles(trades, {}), 2)

    def test_open_partial_lifecycle_is_excluded_from_loss_streak(self):
        trades = [
            {"trade_id": "a", "pnl": -10},
            {"trade_id": "b", "pnl": -2},
        ]
        positions = {"KRW-ETH": {"trade_id": "b"}}
        self.assertEqual(count_consecutive_losing_lifecycles(trades, positions), 1)

    def test_win_resets_consecutive_loss_streak(self):
        trades = [
            {"trade_id": "a", "pnl": -10},
            {"trade_id": "b", "pnl": -2},
            {"trade_id": "c", "pnl": 1},
        ]
        self.assertEqual(count_consecutive_losing_lifecycles(trades, {}), 0)



    def test_gap_above_second_target_closes_both_partial_and_remaining_paper_legs(self):
        state = main.empty_state()
        state["positions"]["KRW-BTC"] = {
            "entry": 100.0,
            "quantity": 10.0,
            "cost_remaining": 1000.0,
            "stop": 98.0,
            "target1": 103.0,
            "target2": 106.0,
            "target1_done": False,
            "strategy": "강한 매집 후보",
            "trade_id": "btc-gap-target-test",
            "opened_at": main.now_utc().isoformat(),
        }

        alerts = main.manage_positions(
            state, {"KRW-BTC": {"trade_price": 108.0}}
        )

        self.assertNotIn("KRW-BTC", state["positions"])
        self.assertEqual(len(state["closed_trades"]), 2)
        self.assertEqual(
            [row["reason"] for row in state["closed_trades"]],
            ["1차 목표 부분매도", "2차 목표"],
        )
        self.assertTrue(all(row["trade_id"] == "btc-gap-target-test" for row in state["closed_trades"]))
        self.assertEqual(len(alerts), 2)
        self.assertAlmostEqual(
            state["daily_realized_pnl"],
            sum(row["pnl"] for row in state["closed_trades"]),
        )

    def test_invalid_nonfinite_or_nonpositive_ticker_price_never_triggers_a_paper_exit(self):
        invalid_prices = (
            float("nan"), float("inf"), float("-inf"), 0, -1, True,
            None, "not-a-price",
        )
        for invalid_price in invalid_prices:
            with self.subTest(invalid_price=invalid_price):
                state = main.empty_state()
                position = {
                    "entry": 100.0,
                    "quantity": 10.0,
                    "cost_remaining": 1000.0,
                    "stop": 98.0,
                    "target1": 103.0,
                    "target2": 106.0,
                    "target1_done": False,
                    "trade_id": "btc-invalid-price-test",
                }
                state["positions"]["KRW-BTC"] = position.copy()

                alerts = main.manage_positions(
                    state, {"KRW-BTC": {"trade_price": invalid_price}}
                )

                self.assertEqual(state["positions"]["KRW-BTC"], position)
                self.assertEqual(state["closed_trades"], [])
                self.assertEqual(alerts, [])


if __name__ == "__main__":
    unittest.main()
