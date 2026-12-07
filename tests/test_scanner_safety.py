import unittest
from unittest.mock import patch

import main


class ScannerSafetyTests(unittest.TestCase):
    def test_stablecoin_markets_are_excluded(self):
        self.assertFalse(main.is_candidate_market("KRW-USDT"))
        self.assertFalse(main.is_candidate_market("KRW-USDC"))
        self.assertFalse(main.is_candidate_market("KRW-USDS"))
        self.assertFalse(main.is_candidate_market("KRW-USD1"))
        self.assertTrue(main.is_candidate_market("KRW-BTC"))
        # STABLE is a separate volatile token, not a USD-pegged stablecoin.
        self.assertTrue(main.is_candidate_market("KRW-STABLE"))

    def test_scanner_uses_latest_closed_candle_not_forming_candle(self):
        candles = [
            {
                "candle_acc_trade_volume": 9999,
                "high_price": 9999,
                "low_price": 1,
                "trade_price": 9999,
                "opening_price": 1,
            }
        ]
        closed = {
            "candle_acc_trade_volume": 2.0,
            "high_price": 103.0,
            "low_price": 99.0,
            "trade_price": 102.0,
            "opening_price": 100.0,
        }
        candles.append(closed)
        candles.extend([
            {
                "candle_acc_trade_volume": 1.0,
                "high_price": 101.0,
                "low_price": 99.0,
                "trade_price": 100.0,
                "opening_price": 99.5,
            }
            for _ in range(20)
        ])
        coin = {
            "market": "KRW-BTC",
            "trade_price": 102.0,
            "signed_change_rate": 0.02,
            "acc_trade_price_24h": 2_000_000_000,
        }
        with patch.object(main, "api", return_value=candles), patch.object(
            main, "append_scan_audit"
        ) as audit_writer:
            result = main.scan_market(coin)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result["ratio"], 2.0)
        self.assertEqual(result["price"], 102.0)
        audit_writer.assert_called_once()
        audit_record = audit_writer.call_args.args[0]
        self.assertTrue(audit_record["eligible"])
        self.assertEqual(audit_record["market"], "KRW-BTC")


    def test_spread_calculation_uses_best_bid_and_ask(self):
        spread = main.calculate_spread_pct({
            "orderbook_units": [{"bid_price": 999, "ask_price": 1001}]
        })
        self.assertAlmostEqual(spread, 0.2)

    def test_malformed_orderbook_is_rejected(self):
        with self.assertRaises(ValueError):
            main.calculate_spread_pct({"orderbook_units": []})

    def test_missing_market_context_fails_closed(self):
        opinion = main.advise(
            {"pattern": 90, "entry_score": 95, "ratio": 3.0, "change": 1.0},
            {"spread_pct": 99.0, "market_change_pct": -99.0},
        )
        self.assertEqual(opinion.action, "REJECT")


    def test_every_excluded_stablecoin_is_blocked_from_new_candidates(self):
        for market in main.EXCLUDED_MARKETS:
            with self.subTest(market=market):
                self.assertFalse(main.is_candidate_market(market))

    def test_existing_excluded_market_position_still_obeys_stop_loss(self):
        state = {
            "cash": 800_000.0,
            "positions": {
                "KRW-RLUSD": {
                    "entry": 100.0,
                    "quantity": 1_000.0,
                    "cost_remaining": 100_000.0,
                    "stop": 95.0,
                    "target1": 103.0,
                    "target2": 106.0,
                    "target1_done": False,
                }
            },
            "closed_trades": [],
            "cooldowns": {},
            "realized_pnl": 0.0,
            "daily_pnl_date": main.datetime.now(main.KST).date().isoformat(),
            "daily_realized_pnl": 0.0,
        }

        alerts = main.manage_positions(
            state, {"KRW-RLUSD": {"trade_price": 90.0}}
        )

        self.assertNotIn("KRW-RLUSD", state["positions"])
        self.assertEqual(state["closed_trades"][-1]["reason"], "손절")
        self.assertEqual(state["closed_trades"][-1]["market"], "KRW-RLUSD")
        self.assertTrue(any("KRW-RLUSD" in alert for alert in alerts))

    def test_missing_ticker_does_not_fabricate_exit_for_legacy_position(self):
        position = {
            "entry": 100.0,
            "quantity": 1_000.0,
            "cost_remaining": 100_000.0,
            "stop": 95.0,
            "target1": 103.0,
            "target2": 106.0,
            "target1_done": False,
        }
        state = {
            "cash": 800_000.0,
            "positions": {"KRW-RLUSD": position.copy()},
            "closed_trades": [],
            "cooldowns": {},
            "realized_pnl": 0.0,
            "daily_pnl_date": main.datetime.now(main.KST).date().isoformat(),
            "daily_realized_pnl": 0.0,
        }

        alerts = main.manage_positions(state, {})

        self.assertEqual(state["positions"]["KRW-RLUSD"], position)
        self.assertEqual(state["closed_trades"], [])
        self.assertEqual(alerts, [])


if __name__ == "__main__":
    unittest.main()
