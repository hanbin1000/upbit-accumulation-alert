import unittest

from ai_advisor import advise
from execution import PaperBroker, UpbitLiveBroker
from performance import calculate_metrics, mark_to_market
from risk_gate import RiskLimits, approve_entry


class AdvisorTests(unittest.TestCase):
    def test_strong_candidate_can_be_buy(self):
        opinion = advise(
            {"pattern": 82, "entry_score": 91, "ratio": 2.4, "change": 2.0},
            {"spread_pct": 0.12, "market_change_pct": 0.5},
        )
        self.assertEqual(opinion.action, "BUY")

    def test_wide_spread_rejects_candidate(self):
        opinion = advise(
            {"pattern": 90, "entry_score": 95, "ratio": 3.0, "change": 1.0},
            {"spread_pct": 1.2, "market_change_pct": 1.0},
        )
        self.assertEqual(opinion.action, "REJECT")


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


if __name__ == "__main__":
    unittest.main()
