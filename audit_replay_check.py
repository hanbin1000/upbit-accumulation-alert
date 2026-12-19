"""Offline consistency checker for persisted V3 scan-audit JSONL records."""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from scoring import classify_candidate, score_candidate


def check_record(record):
    if not isinstance(record, dict):
        return ["invalid_record_shape"]

    issues = []
    if record.get("reason") in {
        "insufficient_candles", "malformed_market_or_candle_data",
        "non_positive_average_volume",
    }:
        return []
    # Legacy schema-v1 audit logs called a zero-range candle "invalid_candle_range".
    # Treat that historical reason as the same explicit flat-candle rejection
    # used by schema-v2, rather than flagging its intentionally-null features.
    if record.get("reason") in {"flat_candle_range", "invalid_candle_range"}:
        candle = record.get("closed_candle")
        if not isinstance(candle, dict):
            return ["missing_flat_candle_evidence"]
        features = record.get("features")
        if features is not None and not isinstance(features, dict):
            return ["invalid_features_shape"]
        try:
            high, low, close, open_price = (
                float(candle["high"]), float(candle["low"]),
                float(candle["close"]), float(candle["open"])
            )
            if not all(math.isfinite(x) for x in (high, low, close, open_price)):
                return ["non_finite_flat_candle_field"]
            if high != low or close != high or open_price != high:
                return ["flat_candle_range_mismatch"]
            if record.get("eligible") is not False or record.get("category") is not None:
                return ["flat_candle_incorrectly_eligible"]
            if isinstance(features, dict) and features.get("close_position") is not None:
                return ["flat_candle_close_position_must_be_null"]
            return []
        except (KeyError, TypeError, ValueError, OverflowError):
            return ["invalid_flat_candle_fields"]
    features = record.get("features")
    candle = record.get("closed_candle")
    if not isinstance(features, dict) or not isinstance(candle, dict):
        return ["missing_features_or_closed_candle"]

    required = (
        "volume_ratio", "average_previous_20_volume", "close_position",
        "ticker_change_24h_pct", "ticker_turnover_24h_krw", "bullish",
    )
    if any(key not in features or features[key] is None for key in required):
        return ["missing_required_feature"]

    try:
        volume_ratio = float(features["volume_ratio"])
        average_volume = float(features["average_previous_20_volume"])
        close_position = float(features["close_position"])
        change_pct = float(features["ticker_change_24h_pct"])
        turnover = float(features["ticker_turnover_24h_krw"])
        bullish = features["bullish"]
        if not all(math.isfinite(x) for x in (
            volume_ratio, average_volume, close_position, change_pct, turnover
        )):
            return ["non_finite_feature"]
        if not isinstance(bullish, bool):
            return ["invalid_bullish_flag"]
        if average_volume <= 0:
            return ["invalid_average_volume"]
        expected_scores = score_candidate(
            volume_ratio, close_position, change_pct, turnover, bullish
        )
        expected_category = classify_candidate(
            volume_ratio, close_position, bullish
        )
    except (TypeError, ValueError, OverflowError):
        return ["invalid_feature_type"]

    if record.get("schema_version", 1) >= 2:
        baseline = record.get("previous_20_closed_candle_volumes")
        if not isinstance(baseline, list) or len(baseline) != 20:
            issues.append("invalid_volume_baseline_evidence")
        else:
            try:
                volumes = [float(item["volume"]) for item in baseline]
                if not all(math.isfinite(value) and value >= 0 for value in volumes):
                    issues.append("invalid_volume_baseline_evidence")
                elif abs(sum(volumes) / 20 - average_volume) > 1e-9:
                    issues.append("volume_baseline_average_mismatch")
            except (KeyError, TypeError, ValueError, OverflowError):
                issues.append("invalid_volume_baseline_evidence")

    if volume_ratio < 1.5:
        expected_reason = "volume_ratio_below_1_5"
    elif expected_category is None:
        expected_reason = "classification_rejected"
    else:
        expected_reason = "candidate"

    actual_scores = record.get("scores")
    if expected_reason in ("candidate", "classification_rejected"):
        if not isinstance(actual_scores, dict):
            issues.append("missing_scores")
        elif (actual_scores.get("pattern"), actual_scores.get("entry_score")) != expected_scores:
            issues.append("score_mismatch")
        if record.get("category") != expected_category:
            issues.append("category_mismatch")
    if record.get("eligible") is not (expected_category is not None and volume_ratio >= 1.5):
        issues.append("eligibility_mismatch")
    if record.get("reason") != expected_reason:
        issues.append("reason_mismatch")

    try:
        high, low, close, open_price = (
            float(candle["high"]), float(candle["low"]),
            float(candle["close"]), float(candle["open"])
        )
        if not all(math.isfinite(x) for x in (high, low, close, open_price)):
            issues.append("non_finite_candle_field")
        elif high <= low:
            issues.append("invalid_candle_range")
        elif close > high or close < low or open_price > high or open_price < low:
            issues.append("invalid_ohlc_bounds")
        else:
            derived_position = (close - low) / (high - low)
            if abs(derived_position - close_position) > 1e-9:
                issues.append("close_position_mismatch")
        if (close > open_price) is not bullish:
            issues.append("bullish_flag_mismatch")
        volume = float(candle["volume"])
        if not math.isfinite(volume) or volume < 0:
            issues.append("invalid_closed_candle_volume")
        elif abs(volume / average_volume - volume_ratio) > 1e-9:
            issues.append("volume_ratio_mismatch")
    except (KeyError, TypeError, ValueError, OverflowError):
        issues.append("invalid_candle_fields")
    return issues


def audit_file(path):
    counts = Counter()
    issue_counts = Counter()
    total = 0
    malformed = 0
    with Path(path).open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            total += 1
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                malformed += 1
                issue_counts["invalid_json"] += 1
                continue
            if not isinstance(record, dict):
                issue_counts["invalid_record_shape"] += 1
                continue
            counts[str(record.get("reason", "missing_reason"))] += 1
            for issue in check_record(record):
                issue_counts[issue] += 1
    return {
        "records": total,
        "malformed_json_lines": malformed,
        "reason_counts": dict(sorted(counts.items())),
        "issue_counts": dict(sorted(issue_counts.items())),
        "passed": malformed == 0 and not issue_counts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit_jsonl", help="Path to scan_audit_v3.jsonl")
    args = parser.parse_args()
    report = audit_file(args.audit_jsonl)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
