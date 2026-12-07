import json
import os
import tempfile
import unittest

from scan_audit import append_scan_audit, build_scan_audit_record


def sample_candles():
    candles = [{
        "candle_date_time_utc": "2026-12-07T00:00:00",
        "candle_acc_trade_volume": 9999,
        "high_price": 9999,
        "low_price": 1,
        "trade_price": 9999,
        "opening_price": 1,
    }]
    candles.append({
        "candle_date_time_utc": "2026-12-07T00:00:00",
        "candle_acc_trade_volume": 30.0,
        "high_price": 103.0,
        "low_price": 99.0,
        "trade_price": 102.0,
        "opening_price": 100.0,
    })
    candles.extend([{
        "candle_date_time_utc": f"2026-12-06T23:{55-index:02d}:00",
        "candle_acc_trade_volume": 1.0 + index,
        "high_price": 101.0,
        "low_price": 99.0,
        "trade_price": 100.0,
        "opening_price": 99.5,
    } for index in range(20)])
    return candles


class ScanAuditTests(unittest.TestCase):
    def setUp(self):
        self.coin = {
            "market": "KRW-BTC",
            "trade_price": 102.0,
            "signed_change_rate": 0.02,
            "acc_trade_price_24h": 2_000_000_000,
        }

    def test_audit_uses_latest_closed_candle_and_same_candidate_classifier(self):
        record = build_scan_audit_record(self.coin, sample_candles(), "2026-12-07T00:01:00+00:00")
        self.assertTrue(record["eligible"])
        self.assertEqual(record["reason"], "candidate")
        self.assertEqual(record["schema_version"], 2)
        self.assertEqual(record["closed_candle"]["volume"], 30.0)
        self.assertEqual(len(record["previous_20_closed_candle_volumes"]), 20)
        self.assertAlmostEqual(record["features"]["volume_ratio"], 30.0 / 10.5)
        self.assertEqual(record["features"]["ticker_change_24h_pct"], 2.0)
        self.assertEqual(record["features"]["ticker_turnover_24h_krw"], 2_000_000_000)
        self.assertEqual(record["closed_candle"]["close"], 102.0)

    def test_flat_closed_candle_is_rejected_even_with_high_volume(self):
        candles = sample_candles()
        candles[1].update({
            "high_price": 102.0,
            "low_price": 102.0,
            "trade_price": 102.0,
            "opening_price": 102.0,
            "candle_acc_trade_volume": 1000.0,
        })
        record = build_scan_audit_record(self.coin, candles)
        self.assertFalse(record["eligible"])
        self.assertEqual(record["reason"], "flat_candle_range")
        self.assertIsNone(record["features"]["close_position"])

    def test_audit_records_rejection_reasons_instead_of_dropping_scans(self):
        record = build_scan_audit_record(self.coin, sample_candles()[:10])
        self.assertFalse(record["eligible"])
        self.assertEqual(record["reason"], "insufficient_candles")

    def test_jsonl_append_is_parseable_and_rotates_to_complete_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "audit.jsonl")
            for index in range(40):
                append_scan_audit({"index": index, "payload": "x" * 100}, path, max_bytes=2048)
            with open(path, encoding="utf-8") as handle:
                rows = [json.loads(line) for line in handle if line.strip()]
            self.assertTrue(rows)
            self.assertLessEqual(os.path.getsize(path), 2048)
            self.assertEqual(rows[-1]["index"], 39)


if __name__ == "__main__":
    unittest.main()
