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
        "schema_version": 2,
        "eligible": True,
        "reason": "candidate",
        "features": features,
        "previous_20_closed_candle_volumes": [
            {"timestamp_utc": f"2026-12-07T00:{index:02d}:00", "volume": 10.0}
            for index in range(20)
        ],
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

    def test_volume_baseline_evidence_corruption_is_detected(self):
        row = candidate_record()
        row["previous_20_closed_candle_volumes"][0]["volume"] = 50.0
        self.assertIn("volume_baseline_average_mismatch", check_record(row))
        row = candidate_record()
        row["previous_20_closed_candle_volumes"].pop()
        self.assertIn("invalid_volume_baseline_evidence", check_record(row))

    def test_jsonl_summary_and_exit_status_signal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "audit.jsonl"
            path.write_text(json.dumps(candidate_record()) + "\n", encoding="utf-8")
            report = audit_file(path)
        self.assertTrue(report["passed"])
        self.assertEqual(report["records"], 1)
        self.assertEqual(report["reason_counts"], {"candidate": 1})

    def test_non_object_json_records_fail_closed_without_crashing(self):
        self.assertEqual(check_record([]), ["invalid_record_shape"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "audit.jsonl"
            path.write_text('[1, 2]\nnull\n7\n"not-an-object"\n', encoding="utf-8")
            report = audit_file(path)
        self.assertFalse(report["passed"])
        self.assertEqual(report["records"], 4)
        self.assertEqual(report["malformed_json_lines"], 0)
        self.assertEqual(report["issue_counts"], {"invalid_record_shape": 4})


if __name__ == "__main__":
    unittest.main()
