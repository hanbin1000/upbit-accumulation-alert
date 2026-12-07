import unittest
from datetime import timedelta
from unittest.mock import patch

import main
from ai_advisor import Opinion


class PaperEntryConsumptionGateTests(unittest.TestCase):
    def test_no_paper_fill_when_consumption_cannot_be_persisted(self):
        state = main.empty_state()
        market = "KRW-BTC"
        candidate = {
            "market": market,
            "price": 100.0,
            "stop": 98.0,
            "target1": 103.0,
            "target2": 106.0,
            "ratio": 2.2,
            "change": 1.2,
            "pattern": 90,
            "entry_score": 95,
            "category": "강한 매집 후보",
        }
        state["pending_approvals"][market] = {
            "status": "approved",
            "expires_at": (main.now_utc() + timedelta(minutes=5)).isoformat(),
            "candidate": {
                "price": 100.0,
                "budget": 200000,
                "entry_score": 95,
            },
        }
        groups = {
            "강한 매집 후보": [candidate],
            "초기 매집 의심 후보": [],
            "거래량 급증 후보": [],
        }
        buy_opinion = Opinion("BUY", 90, ["테스트"], [])

        with patch.object(main, "advise", return_value=buy_opinion), \
             patch.object(main, "TOKEN", "test-token"), \
             patch.object(main, "CHAT_ID", "123"), \
             patch.object(main, "save_state", side_effect=OSError("disk full")), \
             patch.object(main.PAPER_BROKER, "buy") as broker_buy:
            with self.assertRaises(OSError):
                main.open_paper_positions(state, groups)

        # PaperBroker.buy only calculates a local fill; the atomic state commit
        # is what makes it an opened position, and that commit must fail closed.
        broker_buy.assert_called_once()
        self.assertEqual(state["positions"], {})
        self.assertEqual(state["cash"], main.STARTING_CASH)
        self.assertEqual(state["pending_approvals"][market]["status"], "approved")


if __name__ == "__main__":
    unittest.main()
