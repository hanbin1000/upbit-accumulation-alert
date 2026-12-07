import json
import tempfile
import unittest
from pathlib import Path

from audit_replay_check import audit_file, check_record
from scoring import classify_candidate, score_candidate


def candidate_record():
    features = {
        "volume_ratio": 2.0,
        "average_previous_20_volume": 10.0,
        "close_position": 0.75,
        "ticker_change_24h_pct": 2.0,
        "ticker_turnover_24h_krw": 2_000_000_000,
        "bullish": True,
    }
    pattern, entry = score_candidate(2.0, 0.75, 2.0, 2_000_000_000, True)
    return {
        "eligible": True,
        "reason": "candidate",
        "features": features,
        "closed_candle": {"high": 104.0, "low": 100.0, "close": 103.0, "open": 101.0, "volume": 20.0},
        "scores": {"pattern": pattern, "entry_score": entry},
        "category": classify_candidate(2.0, 0.75, True),
    }


class AuditReplayCheckTests(unittest.TestCase):
    def test_valid_candidate_replays_without_mismatch(self):
        self.assertEqual(check_record(candidate_record()), [])

    def test_score_and_candle_feature_corruption_is_detected(self):
        row = candidate_record()
        row["scores"]["entry_score"] += 1
        row["features"]["close_position"] = 0.5
        issues = check_record(row)
        self.assertIn("score_mismatch", issues)
        self.assertIn("close_position_mismatch", issues)
        row = candidate_record()
        row["closed_candle"]["volume"] = 30.0
        self.assertIn("volume_ratio_mismatch", check_record(row))

    def test_jsonl_summary_and_exit_status_signal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "audit.jsonl"
            path.write_text(json.dumps(candidate_record()) + "\n", encoding="utf-8")
            report = audit_file(path)
        self.assertTrue(report["passed"])
        self.assertEqual(report["records"], 1)
        self.assertEqual(report["reason_counts"], {"candidate": 1})


if __name__ == "__main__":
    unittest.main()
