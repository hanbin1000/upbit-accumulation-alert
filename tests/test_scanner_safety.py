import unittest
from unittest.mock import patch

import main


class ScannerSafetyTests(unittest.TestCase):
    def test_stablecoin_markets_are_excluded(self):
        self.assertFalse(main.is_candidate_market("KRW-USDT"))
        self.assertFalse(main.is_candidate_market("KRW-USDC"))
        self.assertTrue(main.is_candidate_market("KRW-BTC"))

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
        with patch.object(main, "api", return_value=candles):
            result = main.scan_market(coin)
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result["ratio"], 2.0)
        self.assertEqual(result["price"], 102.0)


if __name__ == "__main__":
    unittest.main()
