import math
import unittest

from execution import PaperBroker, UpbitLiveBroker, execution_mode


class PaperBrokerValidationTests(unittest.TestCase):
    def setUp(self):
        self.broker = PaperBroker()

    def test_buy_rejects_invalid_price_and_budget(self):
        invalid = [True, False, None, "bad", 0, -1, float("nan"), float("inf"), -float("inf")]
        for value in invalid:
            with self.subTest(price=value), self.assertRaises(ValueError):
                self.broker.buy("KRW-BTC", value, 10_000)
            with self.subTest(budget=value), self.assertRaises(ValueError):
                self.broker.buy("KRW-BTC", 100_000, value)

    def test_sell_rejects_invalid_price_and_quantity(self):
        invalid = [True, False, None, "bad", 0, -1, float("nan"), float("inf"), -float("inf")]
        for value in invalid:
            with self.subTest(price=value), self.assertRaises(ValueError):
                self.broker.sell("KRW-BTC", value, 1.0)
            with self.subTest(quantity=value), self.assertRaises(ValueError):
                self.broker.sell("KRW-BTC", 100_000, value)

    def test_rejects_overflowed_fill_calculations(self):
        with self.assertRaises(ValueError):
            self.broker.buy("KRW-BTC", 1.797e308, 10_000)
        with self.assertRaises(ValueError):
            self.broker.sell("KRW-BTC", 1e308, 1e308)

    def test_constructor_rejects_invalid_fee_and_slippage_rates(self):
        invalid = [True, None, "bad", -0.01, 1, float("nan"), float("inf")]
        for value in invalid:
            with self.subTest(fee=value), self.assertRaises(ValueError):
                PaperBroker(fee_rate=value)
            with self.subTest(slippage=value), self.assertRaises(ValueError):
                PaperBroker(slippage_rate=value)

    def test_valid_paper_round_trip_keeps_expected_costs(self):
        buy = self.broker.buy("KRW-BTC", 100_000, 100_000)
        self.assertEqual(buy["mode"], "PAPER")
        self.assertTrue(math.isfinite(buy["quantity"]))
        self.assertAlmostEqual(buy["spent"], 100_000)
        sell = self.broker.sell("KRW-BTC", 100_000, buy["quantity"])
        self.assertEqual(sell["mode"], "PAPER")
        self.assertTrue(0 < sell["received"] < 100_000)

    def test_live_execution_remains_locked(self):
        self.assertEqual(execution_mode(), "PAPER")
        with self.assertRaises(RuntimeError):
            UpbitLiveBroker()


if __name__ == "__main__":
    unittest.main()
