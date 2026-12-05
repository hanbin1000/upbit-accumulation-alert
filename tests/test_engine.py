import unittest
from datetime import datetime, timezone, timedelta

from ai_advisor import advise, classify_market_regime, analyze_multi_timeframe_trend, calculate_dynamic_risk_profile
from execution import PaperBroker, UpbitLiveBroker
from performance import calculate_metrics, mark_to_market
from risk_gate import RiskLimits, approve_entry
from shadow_portfolio import create_shadow_accounts, seed_shadow_accounts_from_primary
from main import market_cooldown_active


class AdvisorTests(unittest.TestCase):
    def test_dynamic_risk_profile_scales_down_in_high_risk_market(self):
        profile = calculate_dynamic_risk_profile({"level": "고위험"}, {"bias": "상승 우세"})
        self.assertEqual(profile["level"], "방어")
        self.assertEqual(profile["multiplier"], 0.50)

    def test_dynamic_risk_profile_is_conservative_for_mixed_trend(self):
        profile = calculate_dynamic_risk_profile({"level": "정상"}, {"bias": "중립·혼조"})
        self.assertEqual(profile["multiplier"], 0.75)

    def test_dynamic_risk_profile_never_increases_budget(self):
        profile = calculate_dynamic_risk_profile({"level": "정상"}, {"bias": "상승 우세"})
        self.assertLessEqual(profile["multiplier"], 1.0)
        self.assertEqual(profile["multiplier"], 1.0)

    def test_dynamic_risk_profile_reduces_budget_when_data_missing(self):
        profile = calculate_dynamic_risk_profile({"level": "데이터부족"}, {"bias": "데이터 부족"})
        self.assertEqual(profile["multiplier"], 0.70)

    def test_strong_candidate_can_be_buy(self):
        opinion = advise(
            {"pattern": 82, "entry_score": 91, "ratio": 2.4, "change": 2.0},
            {"spread_pct": 0.12, "market_change_pct": 0.5,
             "market_regime": "정상",
             "multi_timeframe": {"bias": "상승 우세"}},
        )
        self.assertEqual(opinion.action, "BUY")

    def test_wide_spread_rejects_candidate(self):
        opinion = advise(
            {"pattern": 90, "entry_score": 95, "ratio": 3.0, "change": 1.0},
            {"spread_pct": 1.2, "market_change_pct": 1.0},
        )
        self.assertEqual(opinion.action, "REJECT")


    def test_market_regime_detects_broad_selloff(self):
        tickers = [
            {"market": f"KRW-COIN{i}", "signed_change_rate": -0.025, "acc_trade_price_24h": 10_000_000_000 - i}
            for i in range(5)
        ]
        tickers.append({"market": "KRW-BTC", "signed_change_rate": -0.03, "acc_trade_price_24h": 20_000_000_000})
        regime = classify_market_regime(tickers)
        self.assertEqual(regime["level"], "고위험")
        self.assertGreaterEqual(regime["negative_ratio_pct"], 80)

    def test_market_regime_explains_btc_crash_even_when_alt_breadth_is_positive(self):
        tickers = [
            {"market": "KRW-BTC", "signed_change_rate": -0.05, "acc_trade_price_24h": 30_000_000_000},
            *[
                {"market": f"KRW-COIN{i}", "signed_change_rate": 0.01,
                 "acc_trade_price_24h": 10_000_000_000 - i}
                for i in range(6)
            ],
        ]
        regime = classify_market_regime(tickers)
        self.assertEqual(regime["level"], "고위험")
        self.assertIn("비트코인 24시간 급락", regime["reason"])
        self.assertGreater(regime["average_change_pct"], 0)

    def test_market_regime_marks_mixed_market_as_caution(self):
        changes = [-0.015, -0.012, -0.005, -0.001, 0.015]
        tickers = [
            {"market": f"KRW-COIN{i}", "signed_change_rate": change, "acc_trade_price_24h": 10_000_000_000 - i}
            for i, change in enumerate(changes)
        ]
        regime = classify_market_regime(tickers)
        self.assertEqual(regime["level"], "주의")

    def test_market_regime_is_normal_when_breadth_is_positive(self):
        tickers = [
            {"market": f"KRW-COIN{i}", "signed_change_rate": 0.01, "acc_trade_price_24h": 10_000_000_000 - i}
            for i in range(6)
        ]
        self.assertEqual(classify_market_regime(tickers)["level"], "정상")

    def test_market_regime_fails_safe_when_sample_is_too_small(self):
        tickers = [
            {"market": "KRW-BTC", "signed_change_rate": 0.01, "acc_trade_price_24h": 10_000_000_000}
        ]
        self.assertEqual(classify_market_regime(tickers)["level"], "데이터부족")

    def test_missing_market_or_btc_data_blocks_new_entry(self):
        candidate = {"pattern": 95, "entry_score": 99, "ratio": 3.0, "change": 1.0}
        missing_market = advise(candidate, {
            "spread_pct": 0.1, "market_change_pct": 0.5,
            "market_regime": "데이터부족",
            "multi_timeframe": {"bias": "상승 우세"},
        })
        missing_btc = advise(candidate, {
            "spread_pct": 0.1, "market_change_pct": 0.5,
            "market_regime": "정상",
            "multi_timeframe": {"bias": "데이터 부족"},
        })
        self.assertEqual(missing_market.action, "WAIT")
        self.assertEqual(missing_btc.action, "WAIT")

    def test_high_risk_market_blocks_new_entry(self):
        opinion = advise(
            {"pattern": 82, "entry_score": 91, "ratio": 2.4, "change": 2.0},
            {"spread_pct": 0.12, "market_change_pct": 0.5, "market_regime": "고위험"},
        )
        self.assertEqual(opinion.action, "WAIT")
        self.assertTrue(any("고위험" in warning for warning in opinion.warnings))


    def test_btc_multi_timeframe_detects_aligned_uptrend_using_closed_candles(self):
        candles = {
            "5m": [{"trade_price": 999}] + [{"trade_price": 112}] + [{"trade_price": 100}] * 12,
            "1h": [{"trade_price": 999}] + [{"trade_price": 106}] + [{"trade_price": 100}] * 6,
            "4h": [{"trade_price": 999}] + [{"trade_price": 108}] + [{"trade_price": 100}] * 6,
        }
        result = analyze_multi_timeframe_trend(candles)
        self.assertEqual(result["alignment"], "상승 정렬")
        self.assertEqual(result["bias"], "상승 우세")
        self.assertAlmostEqual(result["intervals"]["5m"]["change_pct"], 12.0)
        self.assertAlmostEqual(result["intervals"]["1h"]["change_pct"], 6.0)
        self.assertAlmostEqual(result["intervals"]["4h"]["change_pct"], 8.0)

    def test_btc_multi_timeframe_does_not_use_forming_candle(self):
        candles = {
            "5m": [{"trade_price": 500}] + [{"trade_price": 100}] * 13,
            "1h": [{"trade_price": 500}] + [{"trade_price": 100}] * 7,
            "4h": [{"trade_price": 500}] + [{"trade_price": 100}] * 7,
        }
        result = analyze_multi_timeframe_trend(candles)
        self.assertEqual(result["bias"], "중립·혼조")
        self.assertEqual(result["intervals"]["5m"]["change_pct"], 0.0)

    def test_btc_multi_timeframe_marks_missing_interval_as_insufficient(self):
        result = analyze_multi_timeframe_trend({"5m": [], "1h": [], "4h": []})
        self.assertEqual(result["bias"], "데이터 부족")
        self.assertEqual(result["alignment"], "판단 보류")

    def test_btc_downtrend_blocks_new_entry(self):
        opinion = advise(
            {"pattern": 82, "entry_score": 91, "ratio": 2.4, "change": 2.0},
            {"spread_pct": 0.12, "market_change_pct": 0.5,
             "multi_timeframe": {"bias": "하락 우세"}},
        )
        self.assertTrue(any("모두 하락" in warning for warning in opinion.warnings))
        self.assertEqual(opinion.action, "WAIT")


class ReentryCooldownTests(unittest.TestCase):
    def test_recent_exit_enforces_full_cooldown(self):
        now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        recent_exit = (now - timedelta(minutes=30)).isoformat()
        self.assertTrue(market_cooldown_active(recent_exit, now, cooldown_hours=1))

    def test_expired_exit_cooldown_allows_reentry(self):
        now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        old_exit = (now - timedelta(hours=2)).isoformat()
        self.assertFalse(market_cooldown_active(old_exit, now, cooldown_hours=1))

    def test_malformed_exit_timestamp_fails_closed(self):
        now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(market_cooldown_active("not-a-timestamp", now, cooldown_hours=1))

    def test_timezone_naive_exit_timestamp_fails_closed(self):
        now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(market_cooldown_active("2026-12-05T11:00:00", now, cooldown_hours=1))

    def test_future_exit_timestamp_keeps_cooldown_active(self):
        now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        future_exit = (now + timedelta(minutes=5)).isoformat()
        self.assertTrue(market_cooldown_active(future_exit, now, cooldown_hours=1))

    def test_missing_exit_timestamp_does_not_block_first_entry(self):
        now = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        self.assertFalse(market_cooldown_active(None, now, cooldown_hours=1))


class RiskGateTests(unittest.TestCase):
    def test_daily_loss_limit_blocks_entry(self):
        candidate = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        result = approve_entry(
            candidate, 1_000_000, {},
            -30_000,
            limits=RiskLimits(max_daily_loss_krw=30_000),
        )
        self.assertFalse(result["approved"])
        self.assertIn("일일 손실 한도 도달", result["reasons"])

    def test_position_limit_blocks_entry(self):
        candidate = {"market": "KRW-ETH", "entry_score": 95, "pattern": 90}
        positions = {f"KRW-COIN{i}": {} for i in range(5)}
        result = approve_entry(candidate, 1_000_000, positions, 0)
        self.assertFalse(result["approved"])

    def test_invalid_cash_fails_closed(self):
        candidate = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        result = approve_entry(candidate, float("nan"), {}, 0)
        self.assertFalse(result["approved"])
        self.assertEqual(result["budget"], 0)

    def test_invalid_daily_pnl_fails_closed(self):
        candidate = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        result = approve_entry(candidate, 1_000_000, {}, float("inf"))
        self.assertFalse(result["approved"])
        self.assertIn("일일 손익 데이터 오류", result["reasons"])

    def test_malformed_scores_fail_closed(self):
        candidate = {"market": "KRW-BTC", "entry_score": "unknown", "pattern": 90}
        result = approve_entry(candidate, 1_000_000, {}, 0)
        self.assertFalse(result["approved"])
        self.assertIn("진입 점수 미달 또는 데이터 오류", result["reasons"])

    def test_non_krw_market_fails_closed(self):
        candidate = {"market": "BTC-USDT", "entry_score": 95, "pattern": 90}
        result = approve_entry(candidate, 1_000_000, {}, 0)
        self.assertFalse(result["approved"])
        self.assertIn("시장 코드 데이터 오류", result["reasons"])

    def test_stablecoin_markets_are_blocked_by_shared_risk_gate(self):
        for market in ("KRW-USDT", "KRW-USDC", "KRW-RLUSD", "KRW-DAI"):
            with self.subTest(market=market):
                candidate = {"market": market, "entry_score": 99, "pattern": 99}
                result = approve_entry(candidate, 1_000_000, {}, 0)
                self.assertFalse(result["approved"])
                self.assertEqual(result["budget"], 0)
                self.assertIn("전략 제외 시장: 스테이블코인", result["reasons"])

    def test_malformed_positions_fail_closed(self):
        candidate = {"market": "KRW-BTC", "entry_score": 95, "pattern": 90}
        result = approve_entry(candidate, 1_000_000, [], 0)
        self.assertFalse(result["approved"])
        self.assertIn("보유 포지션 데이터 형식 오류", result["reasons"])


class PaperBrokerTests(unittest.TestCase):
    def test_buy_and_sell_include_costs(self):
        broker = PaperBroker(fee_rate=0.0005, slippage_rate=0.001)
        buy = broker.buy("KRW-BTC", 100_000, 200_000)
        sell = broker.sell("KRW-BTC", 100_000, buy["quantity"])
        self.assertGreater(buy["fill_price"], 100_000)
        self.assertLess(sell["fill_price"], 100_000)
        self.assertLess(sell["received"], 200_000)

    def test_live_broker_is_locked(self):
        with self.assertRaises(RuntimeError):
            UpbitLiveBroker()


class PerformanceTests(unittest.TestCase):
    def test_partial_exits_are_grouped_as_one_lifecycle(self):
        state = {
            "cash": 900_000,
            "positions": {},
            "closed_trades": [
                {"market": "KRW-BTC", "trade_id": "t1", "strategy": "강한 매집 후보", "pnl": 2_000},
                {"market": "KRW-BTC", "trade_id": "t1", "strategy": "강한 매집 후보", "pnl": 3_000},
            ],
            "equity_snapshots": [{"equity": 1_000_000}, {"equity": 980_000}],
            "starting_equity": 1_000_000,
        }
        metrics = calculate_metrics(state, 990_000)
        self.assertEqual(metrics["closed_lifecycles"], 1)
        self.assertEqual(metrics["by_strategy_lifecycle"]["강한 매집 후보"]["pnl"], 5_000)
        self.assertAlmostEqual(metrics["max_drawdown_pct"], 2.0)

    def test_mark_to_market_includes_estimated_exit_costs(self):
        broker = PaperBroker()
        state = {
            "cash": 800_000,
            "positions": {
                "KRW-BTC": {"quantity": 1.0, "entry": 200_000, "cost_remaining": 200_000}
            },
        }
        mark = mark_to_market(state, {"KRW-BTC": {"trade_price": 210_000}}, broker)
        self.assertLess(mark["position_value"], 210_000)
        self.assertGreater(mark["equity"], 800_000)

    def test_missing_quote_uses_book_cost_and_is_explicitly_flagged(self):
        state = {
            "cash": 800_000,
            "positions": {
                "KRW-RLUSD": {
                    "quantity": 145.0,
                    "entry": 1_378.0,
                    "cost_remaining": 200_000.0,
                }
            },
        }
        mark = mark_to_market(state, {}, PaperBroker())
        self.assertEqual(mark["position_value"], 200_000.0)
        self.assertEqual(mark["equity"], 1_000_000.0)
        self.assertEqual(mark["unrealized_pnl"], 0.0)
        self.assertEqual(mark["unpriced_markets"], ["KRW-RLUSD"])

    def test_invalid_quotes_never_create_fresh_market_valuation(self):
        for invalid_price in (0, -1, float("nan"), float("inf")):
            with self.subTest(price=invalid_price):
                state = {
                    "cash": 800_000,
                    "positions": {
                        "KRW-BTC": {
                            "quantity": 1.0,
                            "entry": 200_000.0,
                            "cost_remaining": 200_000.0,
                        }
                    },
                }
                mark = mark_to_market(
                    state, {"KRW-BTC": {"trade_price": invalid_price}}, PaperBroker()
                )
                self.assertEqual(mark["position_value"], 200_000.0)
                self.assertEqual(mark["unrealized_pnl"], 0.0)
                self.assertEqual(mark["unpriced_markets"], ["KRW-BTC"])


class ShadowPortfolioTests(unittest.TestCase):
    def test_primary_position_is_seeded_once_into_both_shadow_accounts(self):
        state = {
            "cash": 800_000,
            "positions": {
                "KRW-BTC": {
                    "entry": 100_000, "quantity": 2.0, "cost_remaining": 200_000,
                    "entry_fee": 100, "stop": 98_000, "target1": 103_000,
                    "target2": 106_000, "target1_done": False,
                    "opened_at": "2026-12-05T00:00:00+00:00", "trade_id": "btc-trade-1",
                }
            },
            "shadow_accounts": create_shadow_accounts(1_000_000),
        }
        first = seed_shadow_accounts_from_primary(state)
        self.assertEqual(len(first), 2)
        for account in state["shadow_accounts"].values():
            self.assertEqual(account["cash"], 800_000)
            self.assertIn("KRW-BTC", account["positions"])
            self.assertEqual(account["seeded_primary_trade_ids"], ["btc-trade-1"])

        # Simulate the dynamic shadow account exiting before the primary account.
        state["shadow_accounts"]["dynamic"]["positions"].pop("KRW-BTC")
        dynamic_cash = state["shadow_accounts"]["dynamic"]["cash"]
        second = seed_shadow_accounts_from_primary(state)
        self.assertEqual(second, [])
        self.assertNotIn("KRW-BTC", state["shadow_accounts"]["dynamic"]["positions"])
        self.assertEqual(state["shadow_accounts"]["dynamic"]["cash"], dynamic_cash)

    def test_legacy_shadow_position_is_marked_without_double_debit(self):
        state = {
            "cash": 800_000,
            "positions": {
                "KRW-ETH": {
                    "entry": 50_000, "quantity": 4.0, "cost_remaining": 200_000,
                    "trade_id": "eth-trade-1",
                }
            },
            "shadow_accounts": create_shadow_accounts(1_000_000),
        }
        for account in state["shadow_accounts"].values():
            account["positions"]["KRW-ETH"] = {
                "entry": 50_000, "quantity": 4.0, "cost_remaining": 200_000,
                "trade_id": "eth-trade-1",
            }
            account["cash"] = 800_000
        seeded = seed_shadow_accounts_from_primary(state)
        self.assertEqual(seeded, [])
        for account in state["shadow_accounts"].values():
            self.assertEqual(account["cash"], 800_000)
            self.assertEqual(account["seeded_primary_trade_ids"], ["eth-trade-1"])


if __name__ == "__main__":
    unittest.main()
