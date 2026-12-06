import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import main
from approval_queue import create_pending_approval
from telegram_approval import process_telegram_updates


class ApprovalPersistenceTests(unittest.TestCase):
    def test_approved_callback_and_offset_survive_scanner_restart(self):
        now = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)
        candidate = {
            "market": "KRW-BTC",
            "price": 100_000_000,
            "entry_score": 91,
            "pattern": 84,
            "stop": 98_000_000,
            "target1": 103_000_000,
            "target2": 106_000_000,
            "budget": 100_000,
        }

        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "paper_state_v3.json"
            with patch.object(main, "STATE_FILE", str(state_path)):
                state = main.empty_state()
                request = create_pending_approval(
                    state, "KRW-BTC", candidate, now, ttl_seconds=600
                )
                nonce = request["entry"]["nonce"]
                update = {
                    "update_id": 41,
                    "callback_query": {
                        "id": "callback-persist-1",
                        "from": {"id": 123},
                        "message": {"chat": {"id": 123, "type": "private"}},
                        "data": f"paper:approve:KRW-BTC:{nonce}",
                    },
                }

                result = process_telegram_updates(state, [update], "123", now)
                self.assertEqual(result["approved_markets"], ["KRW-BTC"])
                main.save_state(state)

                # Simulate a fresh scheduled-run process loading the committed state.
                restarted = main.load_state()
                self.assertEqual(
                    restarted["pending_approvals"]["KRW-BTC"]["status"],
                    "approved",
                )
                self.assertEqual(restarted["telegram_update_offset"], 42)

                # A replay after restart cannot create a second approval event.
                replay = process_telegram_updates(restarted, [update], "123", now)
                self.assertEqual(replay["approved_markets"], [])
                self.assertEqual(
                    restarted["pending_approvals"]["KRW-BTC"]["status"],
                    "approved",
                )


if __name__ == "__main__":
    unittest.main()
