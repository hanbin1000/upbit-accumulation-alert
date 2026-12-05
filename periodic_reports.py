"""Weekly and monthly summaries for completed paper-trade periods."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def _parse_closed_at(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(KST)
    except (TypeError, ValueError):
        return None


def _summarize_period(trades, start, end, label):
    selected = []
    for index, trade in enumerate(trades):
        if not isinstance(trade, dict):
            continue
        closed_at = _parse_closed_at(trade.get("closed_at"))
        if closed_at and start <= closed_at.date() < end:
            selected.append((index, trade))

    lifecycles = {}
    for index, trade in selected:
        trade_id = trade.get("trade_id") or f"legacy-{index}"
        lifecycles[trade_id] = lifecycles.get(trade_id, 0.0) + float(trade.get("pnl", 0))
    wins = sum(pnl > 0 for pnl in lifecycles.values())
    losses = sum(pnl < 0 for pnl in lifecycles.values())
    total = sum(float(trade.get("pnl", 0)) for _, trade in selected)
    return (
        f"【{label} 가상매매 결산】",
        f"기간: {start.isoformat()} ~ {(end - timedelta(days=1)).isoformat()}",
        f"청산 기록: {len(selected)}건 · 포지션 종료: {len(lifecycles)}회",
        f"포지션 승률: {wins / len(lifecycles) * 100:.1f}% ({wins}승/{losses}패)" if lifecycles else "포지션 승률: 표본 없음",
        f"실현 손익: {total:+,.0f}원",
        "※ 저장된 최근 최대 200건의 청산 기록 기준이며, 미실현 손익은 포함하지 않습니다.",
    )


def collect_periodic_reports(state, now=None):
    """Return newly due reports once per week/month and persist period markers in state."""
    now = now or datetime.now(KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    today = now.astimezone(KST).date()
    markers = state.setdefault("report_periods", {})
    trades = state.get("closed_trades", [])
    reports = []

    current_week_start = today - timedelta(days=today.weekday())
    current_week_key = current_week_start.isoformat()
    previous_week_key = markers.get("week_start")
    if previous_week_key is None:
        markers["week_start"] = current_week_key
    elif previous_week_key != current_week_key:
        try:
            old_start = date.fromisoformat(previous_week_key)
            if old_start < current_week_start:
                reports.append("\\n".join(_summarize_period(
                    trades, old_start, old_start + timedelta(days=7), "주간"
                )))
        except ValueError:
            pass
        markers["week_start"] = current_week_key

    current_month_key = today.strftime("%Y-%m")
    previous_month_key = markers.get("month")
    if previous_month_key is None:
        markers["month"] = current_month_key
    elif previous_month_key != current_month_key:
        try:
            year, month = map(int, previous_month_key.split("-"))
            old_start = date(year, month, 1)
            new_start = date(today.year, today.month, 1)
            if old_start < new_start:
                reports.append("\\n".join(_summarize_period(
                    trades, old_start, new_start, "월간"
                )))
        except (TypeError, ValueError):
            pass
        markers["month"] = current_month_key

    return reports
