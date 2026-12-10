"""Create a compact, auditable summary of the latest paper-scanner run."""
import json
import os
import sys
from datetime import datetime, timezone, timedelta

from risk_gate import RiskLimits, count_consecutive_losing_lifecycles


def _load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default


def _load_jsonl(path):
    rows = []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    if isinstance(row, dict):
                        rows.append(row)
                except json.JSONDecodeError:
                    continue
    except FileNotFoundError:
        pass
    return rows


def _finite_number(value):
    # bool is an int subclass; never present True/False as financial values.
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _parse_timestamp(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def audit_account_integrity(state):
    """Check that every consumed approval can be linked to a nearby paper lifecycle.

    Approval consumption and the paper position are committed together by the
    current engine. Historical records created by older versions may not satisfy
    this invariant; report them for review without rewriting account history.
    """
    positions = state.get("positions", {})
    positions = positions if isinstance(positions, dict) else {}
    closed = state.get("closed_trades", [])
    closed = [row for row in closed if isinstance(row, dict)] if isinstance(closed, list) else []
    approvals = state.get("pending_approvals", {})
    approvals = approvals if isinstance(approvals, dict) else {}

    unmatched = []
    checked = 0
    tolerance = timedelta(minutes=5)
    for market, approval in approvals.items():
        if not isinstance(approval, dict) or approval.get("status") != "consumed":
            continue
        checked += 1
        consumed_at = _parse_timestamp(approval.get("consumed_at"))
        if consumed_at is None:
            unmatched.append({"market": market, "reason": "missing_or_invalid_consumed_at"})
            continue

        linked = False
        position = positions.get(market)
        if isinstance(position, dict):
            opened_at = _parse_timestamp(position.get("opened_at"))
            if opened_at is not None and abs(opened_at - consumed_at) <= tolerance:
                linked = True

        if not linked:
            for trade in closed:
                if trade.get("market") != market:
                    continue
                opened_at = _parse_timestamp(trade.get("opened_at"))
                if opened_at is not None and abs(opened_at - consumed_at) <= tolerance:
                    linked = True
                    break

        if not linked:
            unmatched.append({"market": market, "reason": "no_matching_open_or_closed_lifecycle"})

    return {
        "status": "review_required" if unmatched else "passed",
        "consumed_approvals_checked": checked,
        "unmatched_consumed_approvals": unmatched,
        "unmatched_count": len(unmatched),
        "matching_window_minutes": int(tolerance.total_seconds() // 60),
    }


def build_paper_run_report(state, audit_rows):
    """Summarize the latest scan batch, virtual account, and deterministic risk limits."""
    snapshots = state.get("equity_snapshots", [])
    latest_snapshot = next(
        (row for row in reversed(snapshots) if isinstance(row, dict) and
         _finite_number(row.get("equity")) is not None),
        None,
    )
    starting = _finite_number(state.get("starting_equity", 1_000_000)) or 0.0
    equity = _finite_number(latest_snapshot.get("equity")) if latest_snapshot else None
    return_pct = ((equity / starting) - 1) * 100 if equity is not None and starting else None

    positions = state.get("positions", {})
    positions = positions if isinstance(positions, dict) else {}
    closed = [row for row in state.get("closed_trades", []) if isinstance(row, dict)]
    # Missing P&L is unknown, never a zero-profit exit.
    closed_pnls = [_finite_number(row.get("pnl")) for row in closed]
    realized = (
        sum(closed_pnls)
        if all(value is not None for value in closed_pnls)
        else None
    )
    open_trade_ids = {
        str(row.get("trade_id")) for row in positions.values()
        if isinstance(row, dict) and row.get("trade_id")
    }
    lifecycle_ids = {
        str(row.get("trade_id")) if row.get("trade_id") else f"legacy-{i}"
        for i, row in enumerate(closed)
    }
    completed_lifecycles = len(lifecycle_ids - open_trade_ids)

    limits = RiskLimits()
    daily_pnl = _finite_number(state.get("daily_realized_pnl"))
    daily_loss_used = max(0.0, -daily_pnl) if daily_pnl is not None else None
    daily_loss_remaining = (
        max(0.0, limits.max_daily_loss_krw - daily_loss_used)
        if daily_loss_used is not None else None
    )
    consecutive_losses = count_consecutive_losing_lifecycles(state.get("closed_trades", []), positions)
    consecutive_losses_text = (
        str(consecutive_losses) if consecutive_losses is not None else "검증 불가"
    )
    max_drawdown = _finite_number(state.get("max_drawdown_pct"))
    risk_controls = {
        "daily_realized_pnl_krw": daily_pnl,
        "daily_loss_limit_krw": limits.max_daily_loss_krw,
        "daily_loss_used_krw": daily_loss_used,
        "daily_loss_remaining_krw": daily_loss_remaining,
        "consecutive_losing_lifecycles": consecutive_losses,
        "consecutive_loss_limit": limits.max_consecutive_losses,
        "max_drawdown_pct_recorded": max_drawdown,
        "open_positions_count": len(positions),
        "max_positions": limits.max_positions,
        "position_slots_remaining": max(0, limits.max_positions - len(positions)),
    }

    approvals = state.get("pending_approvals", {})
    approvals = approvals if isinstance(approvals, dict) else {}
    approval_counts = {"pending": 0, "approved": 0, "consumed": 0, "expired": 0, "rejected": 0}
    for item in approvals.values():
        if isinstance(item, dict):
            status = str(item.get("status", "unknown"))
            if status in approval_counts:
                approval_counts[status] += 1

    valid_rows = []
    for row in audit_rows:
        try:
            stamp = datetime.fromisoformat(str(row.get("scanned_at_utc", "")).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            valid_rows.append((stamp, row))
        except (TypeError, ValueError):
            continue
    latest_scan = {"records": 0, "eligible": 0, "reasons": {}, "candidates": []}
    if valid_rows:
        newest = max(stamp for stamp, _ in valid_rows)
        batch = [(stamp, row) for stamp, row in valid_rows if (newest - stamp).total_seconds() <= 60]
        reasons = {}
        candidates = []
        for _, row in batch:
            reason = str(row.get("reason", "unknown"))
            reasons[reason] = reasons.get(reason, 0) + 1
            if row.get("eligible") is True:
                candidates.append({
                    "market": row.get("market", "UNKNOWN"),
                    "entry_score": (row.get("scores") or {}).get("entry_score"),
                    "pattern": (row.get("scores") or {}).get("pattern"),
                    "category": row.get("category"),
                })
        latest_scan = {
            "records": len(batch),
            "eligible": len(candidates),
            "reasons": reasons,
            "candidates": candidates,
            "latest_record_utc": newest.isoformat(),
        }

    result = {
        "mode": "paper_only",
        "live_orders": "LOCKED",
        "starting_equity_krw": starting,
        "latest_marked_equity_krw": equity,
        "latest_return_pct": return_pct,
        "realized_pnl_from_exit_ledger_krw": realized,
        "closed_exit_records": len(closed),
        "completed_lifecycles_estimate": completed_lifecycles,
        "open_positions": sorted(positions.keys()),
        "risk_controls": risk_controls,
        "approval_status_counts": approval_counts,
        "account_integrity": audit_account_integrity(state),
        "latest_scan": latest_scan,
        "snapshot_timestamp": latest_snapshot.get("timestamp") if latest_snapshot else None,
    }
    equity_text = f"{equity:,.0f}원" if equity is not None else "평가 스냅샷 없음"
    return_text = f"{return_pct:+.2f}%" if return_pct is not None else "계산 불가"
    candidate_text = ", ".join(
        f"{item['market']}({item['entry_score']})" for item in latest_scan["candidates"]
    ) or "없음"
    daily_remaining_text = (
        f"{daily_loss_remaining:,.0f}원" if daily_loss_remaining is not None else "데이터 없음"
    )
    drawdown_text = f"{max_drawdown:.2f}%" if max_drawdown is not None else "데이터 없음"
    markdown = "\n".join([
        "### 가상매매 계정 요약",
        "- 운용 모드: PAPER ONLY · 실거래 주문 잠금",
        f"- 시작자산: {starting:,.0f}원 · 최근 평가자산: {equity_text} · 누적 수익률(스냅샷 기준): {return_text}",
        f"- 청산 기록: {len(closed)}건 · 완료 포지션(추정): {completed_lifecycles}회 · 실현 손익 합계: {f'{realized:+,.0f}원' if realized is not None else '검증 불가'}",
        f"- 보유 포지션: {len(positions)}개" + (f" ({', '.join(sorted(positions))})" if positions else ""),
        f"- 위험 한도: 일일 손실 잔여 {daily_remaining_text} · 연속 손실 {consecutive_losses_text}/{limits.max_consecutive_losses} · 기록 MDD {drawdown_text} · 보유 슬롯 {len(positions)}/{limits.max_positions}",
        f"- 승인 대기: {approval_counts['pending']}건 · 승인됨: {approval_counts['approved']}건 · 소비됨: {approval_counts['consumed']}건 · 만료: {approval_counts['expired']}건",
        f"- 계좌 무결성: {result['account_integrity']['status']} · 소비 승인 연결 확인 {result['account_integrity']['consumed_approvals_checked']}건 · 연결 불명 {result['account_integrity']['unmatched_count']}건",
        f"- 최신 스캔 배치: {latest_scan['records']}개 기록 · 후보 {latest_scan['eligible']}개 · 후보 목록: {candidate_text}",
        "- 참고: 평가자산은 마지막 저장 스냅샷이며, 실현 손익은 청산 원장 합계입니다. 위험 수치는 저장된 상태 기준이며 후보는 매수 확정이 아닙니다.",
    ])
    result["markdown"] = markdown
    return result


def main():
    state_path = sys.argv[1] if len(sys.argv) > 1 else "paper_state_v3.json"
    audit_path = sys.argv[2] if len(sys.argv) > 2 else "scan_audit_v3.jsonl"
    state = _load_json(state_path, {})
    audit_rows = _load_jsonl(audit_path)
    report = build_paper_run_report(state, audit_rows)
    output = json.dumps(report, ensure_ascii=False, indent=2)
    print(output)
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("\n" + report["markdown"] + "\n")


if __name__ == "__main__":
    main()
