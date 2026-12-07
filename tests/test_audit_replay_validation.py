import unittest

from audit_replay_check import check_record


def valid_record():
    return {
        "schema_version": 2,
        "eligible": False,
        "reason": "volume_ratio_below_1_5",
        "category": None,
        "features": {
            "volume_ratio": 1.0,
            "average_previous_20_volume": 10.0,
            "close_position": 0.5,
            "ticker_change_24h_pct": 0.0,
            "ticker_turnover_24h_krw": 2_000_000_000.0,
            "bullish": True,
        },
        "closed_candle": {
            "high": 102.0,
            "low": 98.0,
            "close": 100.0,
            "open": 99.0,
            "volume": 10.0,
        },
        "previous_20_closed_candle_volumes": [
            {"volume": 10.0} for _ in range(20)
        ],
    }


class AuditReplayValidationTests(unittest.TestCase):
    def test_rejects_open_above_candle_high(self):
        record = valid_record()
        record["closed_candle"]["open"] = 103.0
        self.assertIn("invalid_ohlc_bounds", check_record(record))

    def test_rejects_close_below_candle_low(self):
        record = valid_record()
        record["closed_candle"]["close"] = 97.0
        self.assertIn("invalid_ohlc_bounds", check_record(record))

    def test_accepts_consistent_ohlc_bounds(self):
        self.assertEqual(check_record(valid_record()), [])


if __name__ == "__main__":
    unittest.main()

