"""Deterministic, secret-free audit records for live paper-scanner inputs."""
import json
import os
from datetime import datetime, timezone

from scoring import classify_candidate, score_candidate

DEFAULT_AUDIT_PATH = "scan_audit_v3.jsonl"
DEFAULT_MAX_BYTES = 2_000_000


def build_scan_audit_record(coin, candles, scanned_at=None):
    """Describe exact ticker, closed-candle, and 20-bar volume-baseline inputs."""
    scanned_at = scanned_at or datetime.now(timezone.utc).isoformat()
    market = str(coin.get("market", "UNKNOWN"))
    record = {
        "schema_version": 2,
        "scanned_at_utc": scanned_at,
        "market": market,
        "ticker": {
            "trade_price": coin.get("trade_price"),
            "signed_change_rate": coin.get("signed_change_rate"),
            "acc_trade_price_24h": coin.get("acc_trade_price_24h"),
        },
        "eligible": False,
        "reason": None,
    }
    if len(candles) < 22:
        record["reason"] = "insufficient_candles"
        record["candle_count"] = len(candles)
        return record

    # Upbit's first row is forming; index 1 is the latest closed candle.
    last = candles[1]
    previous = candles[2:22]
    try:
        previous_volumes = [
            {
                "timestamp_utc": row.get("candle_date_time_utc"),
                "volume": float(row["candle_acc_trade_volume"]),
            }
            for row in previous
        ]
        average_volume = sum(row["volume"] for row in previous_volumes) / 20
        volume = float(last["candle_acc_trade_volume"])
        high = float(last["high_price"])
        low = float(last["low_price"])
        close = float(last["trade_price"])
        open_price = float(last["opening_price"])
        change_pct = float(coin["signed_change_rate"]) * 100
        turnover = float(coin["acc_trade_price_24h"])
        price = float(coin["trade_price"])
    except (KeyError, TypeError, ValueError, OverflowError):
        record["reason"] = "malformed_market_or_candle_data"
        return record

    record["closed_candle"] = {
        "timestamp_utc": last.get("candle_date_time_utc"),
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    }
    record["previous_20_closed_candle_volumes"] = previous_volumes
    record["features"] = {
        "average_previous_20_volume": average_volume,
        "volume_ratio": (volume / average_volume) if average_volume > 0 else None,
        "close_position": ((close - low) / (high - low)) if high > low else None,
        "bullish": close > open_price,
        "ticker_change_24h_pct": change_pct,
        "ticker_turnover_24h_krw": turnover,
    }
    if average_volume <= 0:
        record["reason"] = "non_positive_average_volume"
        return record
    if high <= low:
        record["reason"] = "invalid_candle_range"
        return record

    volume_ratio = volume / average_volume
    close_position = (close - low) / (high - low)
    bullish = close > open_price
    if volume_ratio < 1.5:
        record["reason"] = "volume_ratio_below_1_5"
        return record

    pattern, entry_score = score_candidate(
        volume_ratio, close_position, change_pct, turnover, bullish
    )
    category = classify_candidate(volume_ratio, close_position, bullish)
    record["scores"] = {"pattern": pattern, "entry_score": entry_score}
    record["category"] = category
    record["eligible"] = category is not None
    record["reason"] = "candidate" if category is not None else "classification_rejected"
    return record


def append_scan_audit(record, path=DEFAULT_AUDIT_PATH, max_bytes=DEFAULT_MAX_BYTES):
    """Append one JSONL event and bound disk use by retaining newest complete lines."""
    if max_bytes < 1024:
        raise ValueError("max_bytes must be at least 1024")
    line = (json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    if len(line) > max_bytes:
        raise ValueError("single audit record exceeds max_bytes")
    with open(path, "ab") as handle:
        handle.write(line)
    if os.path.getsize(path) > max_bytes:
        with open(path, "rb") as handle:
            data = handle.read()
        retained = data[-max_bytes:]
        if b"\n" in retained:
            retained = retained.split(b"\n", 1)[1]
        with open(path, "wb") as handle:
            handle.write(retained)
