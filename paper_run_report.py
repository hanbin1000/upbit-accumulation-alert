"""Create a compact, auditable summary of the latest paper-scanner run."""
import json
import os
import sys
from datetime import datetime, timezone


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


def build_paper_run_report(state, audit_rows):
    """Summarize the latest scan batch and persisted virtual-account ledger."""
    snapshots = state.get("equity_snapshots", [])
    latest_snapshot = next(
        (row for row in reversed(snapshots) if isinstance(row, dict) and
         isinstance(row.get("equity"), (int, float))),
        None,
    )
    starting = float(state.get("starting_equity", 1_000_000) or 0)
    equity = float(latest_snapshot["equity"]) if latest_snapshot else None
    return_pct = ((equity / starting) - 1) * 100 if equity is not None and starting else None

    positions = state.get("positions", {})
    positions = positions if isinstance(positions, dict) else {}
    closed = [row for row in state.get("closed_trades", []) if isinstance(row, dict)]
    realized = sum(float(row.get("pnl", 0) or 0) for row in closed)
    open_trade_ids = {
        str(row.get("trade_id")) for row in positions.values()
        if isinstance(row, dict) and row.get("trade_id")
    }
    lifecycle_ids = {
        str(row.get("trade_id")) if row.get("trade_id") else f"legacy-{i}"
        for i, row in enumerate(closed)
    }
    completed_lifecycles = len(lifecycle_ids - open_trade_ids)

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
        "approval_status_counts": approval_counts,
        "latest_scan": latest_scan,
        "snapshot_timestamp": latest_snapshot.get("timestamp") if latest_snapshot else None,
    }
    equity_text = f"{equity:,.0f}원" if equity is not None else "평가 스냅샷 없음"
    return_text = f"{return_pct:+.2f}%" if return_pct is not None else "계산 불가"
    candidate_text = ", ".join(
        f"{item['market']}({item['entry_score']})" for item in latest_scan["candidates"]
    ) or "없음"
    markdown = "\n".join([
        "### 가상매매 계정 요약",
        f"- 운용 모드: PAPER ONLY · 실거래 주문 잠금",
        f"- 시작자산: {starting:,.0f}원 · 최근 평가자산: {equity_text} · 누적 수익률(스냅샷 기준): {return_text}",
        f"- 청산 기록: {len(closed)}건 · 완료 포지션(추정): {completed_lifecycles}회 · 실현 손익 합계: {realized:+,.0f}원",
        f"- 보유 포지션: {len(positions)}개" + (f" ({', '.join(sorted(positions))})" if positions else ""),
        f"- 승인 대기: {approval_counts['pending']}건 · 승인됨: {approval_counts['approved']}건 · 소비됨: {approval_counts['consumed']}건 · 만료: {approval_counts['expired']}건",
        f"- 최신 스캔 배치: {latest_scan['records']}개 기록 · 후보 {latest_scan['eligible']}개 · 후보 목록: {candidate_text}",
        "- 참고: 평가자산은 마지막 저장 스냅샷이며, 실현 손익은 청산 원장 합계입니다. 후보는 매수 확정이 아닙니다.",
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
