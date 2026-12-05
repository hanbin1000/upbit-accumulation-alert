import unittest
from ai_advisor import advise
from execution import PaperBroker, UpbitLiveBroker, execution_mode
from risk_gate import approve_entry

class SafetyTests(unittest.TestCase):
    def test_live_is_always_locked(self):
        self.assertEqual(execution_mode(), "PAPER")
        with self.assertRaises(RuntimeError):
            UpbitLiveBroker()

    def test_risk_gate_rejects_weak_signal(self):
        c={"market":"KRW-BTC","entry_score":60,"pattern":50}
        result=approve_entry(c, 500000, {}, 0)
        self.assertFalse(result["approved"])
        self.assertEqual(result["budget"], 0)

    def test_daily_loss_stops_new_entries(self):
        c={"market":"KRW-BTC","entry_score":95,"pattern":90}
        self.assertFalse(approve_entry(c,500000,{},-30000)["approved"])

    def test_paper_fill_includes_costs(self):
        fill=PaperBroker().buy("KRW-BTC",100,10000)
        self.assertEqual(fill["mode"],"PAPER")
        self.assertGreater(fill["fill_price"],100)
        self.assertGreater(fill["fee"],0)

    def test_paper_sell_deducts_slippage_and_fee(self):
        broker=PaperBroker(fee_rate=0.0005, slippage_rate=0.001)
        fill=broker.sell("KRW-BTC",100,10)
        self.assertEqual(fill["mode"],"PAPER")
        self.assertLess(fill["fill_price"],100)
        self.assertGreater(fill["fee"],0)
        self.assertLess(fill["received"],1000)

    def test_round_trip_has_realistic_negative_cost(self):
        broker=PaperBroker(fee_rate=0.0005, slippage_rate=0.001)
        buy=broker.buy("KRW-BTC",100,10000)
        sell=broker.sell("KRW-BTC",100,buy["quantity"])
        self.assertLess(sell["received"],buy["spent"])

    def test_advisor_returns_valid_action(self):
        c={"pattern":80,"entry_score":90,"ratio":2.2,"change":1.2}
        self.assertIn(advise(c).action,("BUY","WAIT","REJECT"))

if __name__ == "__main__":
    unittest.main()
