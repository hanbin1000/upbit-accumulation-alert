"""Paper-account performance metrics; all values are estimates after simulated costs."""
from collections import defaultdict
import math


def mark_to_market(state, ticker_by_market, broker):
    """Mark positions with live quotes; use book cost and flag missing/invalid quotes."""
    cash = float(state.get("cash", 0))
    unrealized = 0.0
    position_value = 0.0
    unpriced_markets = []
    for market, position in state.get("positions", {}).items():
        ticker = ticker_by_market.get(market)
        try:
            price = float(ticker["trade_price"]) if isinstance(ticker, dict) else 0.0
        except (KeyError, TypeError, ValueError):
            price = 0.0

        # Never substitute entry price for a missing quote: that can make stale
        # holdings look freshly valued. Preserve book cost in equity and expose
        # the market as unpriced until a valid quote is available.
        if not math.isfinite(price) or price <= 0:
            book_cost = float(position["cost_remaining"])
            position_value += book_cost
            unpriced_markets.append(market)
            continue

        proceeds = broker.sell(market, price, float(position["quantity"]))["received"]
        position_value += proceeds
        unrealized += proceeds - float(position["cost_remaining"])
    return {
        "cash": cash,
        "position_value": position_value,
        "equity": cash + position_value,
        "unrealized_pnl": unrealized,
        "unpriced_markets": unpriced_markets,
    }


def calculate_metrics(state, equity_now=None):
    """Closed-trade stats use recorded exit legs; partial exits count as exit legs."""
    # Match the report's stated 200-exit rolling window.
    trades = state.get("closed_trades", [])[-200:]
    valid_trades = [(i, t) for i, t in enumerate(trades) if isinstance(t, dict)]
    pnls = [float(t.get("pnl", 0)) for _, t in valid_trades]

    # Group partial exits into one position lifecycle when a trade_id exists.
    # Legacy records without IDs remain separate observations.
    lifecycles = {}
    for index, trade in valid_trades:
        key = trade.get("trade_id") or f"legacy-exit-{index}"
        row = lifecycles.setdefault(key, {
            "market": trade.get("market") or "UNKNOWN",
            "strategy": trade.get("strategy") or "기존 기록/미분류",
            "pnl": 0.0,
            "opened_at": trade.get("opened_at"),
            "last_closed_at": trade.get("closed_at") or "",
            "final_reason": trade.get("reason") or "기록 없음",
        })
        row["pnl"] += float(trade.get("pnl", 0))
        # Records are chronological in the normal ledger; retain the latest
        # close reason so a partial target followed by a stop is classified
        # by the actual final exit, not counted as two separate outcomes.
        closed_at = trade.get("closed_at") or ""
        if closed_at >= row["last_closed_at"]:
            row["last_closed_at"] = closed_at
            row["final_reason"] = trade.get("reason") or "기록 없음"
    open_lifecycle_ids = {
        str(position.get("trade_id"))
        for position in state.get("positions", {}).values()
        if isinstance(position, dict) and position.get("trade_id")
    }
    # A position with one or more partial exit legs is still open. Exclude it
    # from completed-lifecycle win rates and strategy reviews until its final
    # remaining quantity has been closed.
    lifecycle_rows = [
        row for key, row in lifecycles.items()
        if key not in open_lifecycle_ids
    ]
    # Pair a stop-loss lifecycle with the next completed lifecycle in the same market.
    by_market_chronological = defaultdict(list)
    for lifecycle in lifecycle_rows:
        if lifecycle.get('market') and lifecycle.get('opened_at') and lifecycle.get('last_closed_at'):
            by_market_chronological[lifecycle['market']].append(lifecycle)
    post_stop_reentries = {'count': 0, 'wins': 0, 'pnl': 0.0, 'average_pnl': 0.0, 'win_rate_pct': 0.0}
    post_stop_reentries_by_market = defaultdict(lambda: {'count': 0, 'wins': 0, 'pnl': 0.0, 'average_pnl': 0.0, 'win_rate_pct': 0.0})
    for rows in by_market_chronological.values():
        rows.sort(key=lambda row: row['opened_at'])
        for previous, current in zip(rows, rows[1:]):
            if previous['final_reason'] == '손절' and current['opened_at'] >= previous['last_closed_at']:
                post_stop_reentries['count'] += 1
                post_stop_reentries['wins'] += int(current['pnl'] > 0)
                post_stop_reentries['pnl'] += current['pnl']
                market_stat = post_stop_reentries_by_market[previous['market']]
                market_stat['count'] += 1
                market_stat['wins'] += int(current['pnl'] > 0)
                market_stat['pnl'] += current['pnl']
    if post_stop_reentries['count']:
        post_stop_reentries['average_pnl'] = post_stop_reentries['pnl'] / post_stop_reentries['count']
        post_stop_reentries['win_rate_pct'] = post_stop_reentries['wins'] / post_stop_reentries['count'] * 100
    for market_stat in post_stop_reentries_by_market.values():
        market_stat['average_pnl'] = market_stat['pnl'] / market_stat['count']
        market_stat['win_rate_pct'] = market_stat['wins'] / market_stat['count'] * 100
    by_final_exit_reason = defaultdict(lambda: {"count": 0, "wins": 0, "pnl": 0.0})
    for lifecycle in lifecycle_rows:
        reason_row = by_final_exit_reason[lifecycle["final_reason"]]
        reason_row["count"] += 1
        reason_row["wins"] += int(lifecycle["pnl"] > 0)
        reason_row["pnl"] += lifecycle["pnl"]
    for reason_row in by_final_exit_reason.values():
        reason_row["win_rate_pct"] = reason_row["wins"] / reason_row["count"] * 100
        reason_row["average_pnl"] = reason_row["pnl"] / reason_row["count"]

    def lifecycle_aggregate(field, fallback):
        grouped = defaultdict(lambda: {"count": 0, "wins": 0, "pnl": 0.0})
        for lifecycle in lifecycle_rows:
            key = lifecycle.get(field) or fallback
            pnl = lifecycle["pnl"]
            row = grouped[key]
            row["count"] += 1
            row["wins"] += int(pnl > 0)
            row["pnl"] += pnl
        for row in grouped.values():
            row["win_rate_pct"] = row["wins"] / row["count"] * 100 if row["count"] else 0.0
            row["average_pnl"] = row["pnl"] / row["count"] if row["count"] else 0.0
            row["review"] = (
                "검토 권고" if row["count"] >= 20 and row["average_pnl"] < 0
                else ("표본 부족" if row["count"] < 20 else "유지 관찰")
            )
        return dict(grouped)

    by_strategy_lifecycle = lifecycle_aggregate("strategy", "기존 기록/미분류")
    by_market_lifecycle = lifecycle_aggregate("market", "UNKNOWN")
    lifecycle_pnls = [row["pnl"] for row in lifecycle_rows]
    lifecycle_wins = sum(p > 0 for p in lifecycle_pnls)
    lifecycle_losses = sum(p < 0 for p in lifecycle_pnls)
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = gross_profit / gross_loss if gross_loss else (None if not gross_profit else 0.0)

    def aggregate(field, fallback):
        grouped = defaultdict(lambda: {"count": 0, "wins": 0, "pnl": 0.0})
        for trade in trades:
            if not isinstance(trade, dict):
                continue
            key = trade.get(field) or fallback
            pnl = float(trade.get("pnl", 0))
            row = grouped[key]
            row["count"] += 1
            row["wins"] += int(pnl > 0)
            row["pnl"] += pnl
        for row in grouped.values():
            row["win_rate_pct"] = row["wins"] / row["count"] * 100 if row["count"] else 0.0
            row["average_pnl"] = row["pnl"] / row["count"] if row["count"] else 0.0
        return dict(grouped)

    by_market = aggregate("market", "UNKNOWN")
    by_strategy = aggregate("strategy", "기존 기록/미분류")

    snapshots = state.get("equity_snapshots", [])
    values = [float(s["equity"]) for s in snapshots if isinstance(s, dict) and "equity" in s]
    if equity_now is not None:
        values.append(float(equity_now))
    peak = None
    max_drawdown = 0.0
    for value in values:
        peak = value if peak is None else max(peak, value)
        if peak and peak > 0:
            max_drawdown = max(max_drawdown, (peak - value) / peak * 100)

    # Snapshots are intentionally bounded. Preserve the all-time observed
    # peak and drawdown separately so trimming old rows cannot erase risk history.
    stored_peak = float(state.get("peak_equity", 0.0) or 0.0)
    if equity_now is not None and stored_peak > 0:
        max_drawdown = max(
            max_drawdown,
            max(0.0, (stored_peak - float(equity_now)) / stored_peak * 100),
        )
    max_drawdown = max(max_drawdown, float(state.get("max_drawdown_pct", 0.0) or 0.0))

    starting = float(state.get("starting_equity", 1_000_000))
    current_equity = float(equity_now if equity_now is not None else (values[-1] if values else starting))
    return {
        "closed_exit_legs": len(pnls),
        "closed_lifecycles": len(lifecycle_rows),
        "lifecycle_wins": lifecycle_wins,
        "lifecycle_losses": lifecycle_losses,
        "lifecycle_win_rate_pct": lifecycle_wins / len(lifecycle_pnls) * 100 if lifecycle_pnls else 0.0,
        "by_strategy_lifecycle": by_strategy_lifecycle,
        "by_market_lifecycle": by_market_lifecycle,
        "by_final_exit_reason": dict(by_final_exit_reason),
        "post_stop_reentries": post_stop_reentries,
        "post_stop_reentries_by_market": dict(post_stop_reentries_by_market),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": (len(wins) / len(pnls) * 100) if pnls else 0.0,
        "gross_profit": gross_profit,
        "gross_loss": gross_loss,
        "net_realized": sum(pnls),
        "average_win": gross_profit / len(wins) if wins else 0.0,
        "average_loss": -gross_loss / len(losses) if losses else 0.0,
        "profit_factor": profit_factor,
        "max_drawdown_pct": max_drawdown,
        "equity": current_equity,
        "total_return_pct": ((current_equity / starting) - 1) * 100 if starting else 0.0,
        "by_market": by_market,
        "by_strategy": by_strategy,
    }


def compare_dynamic_vs_fixed_budget(state, starting_equity=None):
    """Approximate same-trade-outcome comparison; not a full alternate-path backtest."""
    grouped = {}
    for index, trade in enumerate(state.get("closed_trades", [])[-200:]):
        if not isinstance(trade, dict):
            continue
        try:
            multiplier = float(trade.get("risk_multiplier"))
            pnl = float(trade.get("pnl", 0))
        except (TypeError, ValueError):
            continue
        if not 0 < multiplier <= 1:
            continue
        key = trade.get("trade_id") or f"legacy-{index}"
        row = grouped.setdefault(key, {
            "opened_at": trade.get("opened_at") or "",
            "dynamic_pnl": 0.0, "fixed_pnl": 0.0, "multipliers": set(),
        })
        row["dynamic_pnl"] += pnl
        row["fixed_pnl"] += pnl / multiplier
        row["multipliers"].add(multiplier)

    # A partial exit is not a completed position outcome. Keep the
    # same-trade normalization conservative by excluding any lifecycle whose
    # trade_id is still present in the open-position ledger.
    open_lifecycle_ids = {
        str(position.get("trade_id"))
        for position in state.get("positions", {}).values()
        if isinstance(position, dict) and position.get("trade_id")
    }
    rows = [
        row for key, row in grouped.items()
        if len(row["multipliers"]) == 1 and key not in open_lifecycle_ids
    ]
    rows.sort(key=lambda row: row["opened_at"])
    dynamic_curve = fixed_curve = dynamic_peak = fixed_peak = 0.0
    dynamic_mdd = fixed_mdd = 0.0
    for row in rows:
        dynamic_curve += row["dynamic_pnl"]
        fixed_curve += row["fixed_pnl"]
        dynamic_peak = max(dynamic_peak, dynamic_curve)
        fixed_peak = max(fixed_peak, fixed_curve)
        dynamic_mdd = max(dynamic_mdd, dynamic_peak - dynamic_curve)
        fixed_mdd = max(fixed_mdd, fixed_peak - fixed_curve)
    return {
        "lifecycles": len(rows),
        "dynamic_pnl": sum(row["dynamic_pnl"] for row in rows),
        "fixed_budget_estimated_pnl": sum(row["fixed_pnl"] for row in rows),
        "dynamic_realized_drawdown_krw": dynamic_mdd,
        "fixed_budget_estimated_drawdown_krw": fixed_mdd,
        "starting_equity": float(starting_equity if starting_equity is not None else state.get("starting_equity", 1_000_000)),
    }


def record_equity_snapshot(state, mark, timestamp, max_points=2000):
    snapshots = state.setdefault("equity_snapshots", [])
    equity = round(float(mark["equity"]), 2)
    prior_peak = float(state.get("peak_equity", 0.0) or 0.0)
    if prior_peak <= 0:
        prior_peak = max(
            (float(row["equity"]) for row in snapshots
             if isinstance(row, dict) and "equity" in row),
            default=equity,
        )
    peak = max(prior_peak, equity)
    prior_mdd = float(state.get("max_drawdown_pct", 0.0) or 0.0)
    drawdown = (peak - equity) / peak * 100 if peak > 0 else 0.0
    state["peak_equity"] = round(peak, 2)
    state["max_drawdown_pct"] = round(max(prior_mdd, drawdown), 6)
    snapshots.append({
        "timestamp": timestamp,
        "equity": equity,
        "unrealized_pnl": round(float(mark["unrealized_pnl"]), 2),
    })
    state["equity_snapshots"] = snapshots[-max_points:]


def format_metrics(metrics):
    factor = metrics["profit_factor"]
    factor_text = "산출 전" if factor is None else ("손실 없음" if factor == 0 and metrics["gross_profit"] > 0 else f"{factor:.2f}")
    lines = [
        "【가상매매 성과 분석】",
        f"청산 기록(부분매도 포함): {metrics['closed_exit_legs']}건",
        f"청산 기록 기준 승률: {metrics['win_rate_pct']:.1f}% ({metrics['wins']}승/{metrics['losses']}패)",
        f"포지션 단위 승률: {metrics.get('lifecycle_win_rate_pct', 0.0):.1f}% ({metrics.get('lifecycle_wins', 0)}승/{metrics.get('lifecycle_losses', 0)}패)",
        f"실현 손익 합계: {metrics['net_realized']:+,.0f}원",
        f"평균 이익/손실: {metrics['average_win']:+,.0f}원 / {metrics['average_loss']:+,.0f}원",
        f"수익 팩터: {factor_text}",
        f"총 평가자산: {metrics['equity']:,.0f}원",
        f"누적 수익률: {metrics['total_return_pct']:+.2f}%",
        f"관측 구간 최대 낙폭(MDD): {metrics['max_drawdown_pct']:.2f}%",
    ]
    if metrics["by_market"]:
        leaders = sorted(metrics["by_market"].items(), key=lambda item: item[1]["pnl"], reverse=True)[:3]
        lines.append("종목별 실현 손익 상위: " + ", ".join(f"{m} {v['pnl']:+,.0f}원({v['win_rate_pct']:.0f}% 승률)" for m, v in leaders))
    if metrics["by_strategy"]:
        lines.append("【전략별 성적 · 청산 기록 기준】")
        for name, row in sorted(metrics["by_strategy"].items(), key=lambda item: item[1]["pnl"], reverse=True):
            lines.append(f"{name}: {row['count']}건 · 손익 {row['pnl']:+,.0f}원 · 승률 {row['win_rate_pct']:.1f}% · 평균 {row['average_pnl']:+,.0f}원")
    lines.append("【전략별 포지션 단위 평가】")
    if metrics.get("by_strategy_lifecycle"):
        for name, row in sorted(metrics["by_strategy_lifecycle"].items(), key=lambda item: item[1]["pnl"], reverse=True):
            lines.append(f"{name}: {row['count']}회 · 승률 {row['win_rate_pct']:.1f}% · 합산손익 {row['pnl']:+,.0f}원 · 평균 {row['average_pnl']:+,.0f}원 · {row['review']}")
    lines.append("【종목별 포지션 단위 평가】")
    if metrics.get("by_market_lifecycle"):
        for market, row in sorted(metrics["by_market_lifecycle"].items(), key=lambda item: item[1]["pnl"], reverse=True):
            lines.append(f"{market}: {row['count']}회 · 승률 {row['win_rate_pct']:.1f}% · 합산손익 {row['pnl']:+,.0f}원 · 평균 {row['average_pnl']:+,.0f}원 · {row['review']}")
    lines.append(f"포지션 종료 기준 표본: {metrics.get('closed_lifecycles', 0)}회")
    reentries = metrics.get("post_stop_reentries", {})
    lines.append("【손절 후 동일 종목 재진입 성적】")
    lines.append(f"재진입 {reentries.get('count', 0)}회 · 승률 {reentries.get('win_rate_pct', 0.0):.1f}% · 합산손익 {reentries.get('pnl', 0.0):+,.0f}원 · 평균 {reentries.get('average_pnl', 0.0):+,.0f}원")
    if metrics.get("by_final_exit_reason"):
        lines.append("【포지션 최종 청산 사유】")
        for reason, row in sorted(metrics["by_final_exit_reason"].items(), key=lambda item: item[1]["count"], reverse=True):
            lines.append(f"{reason}: {row['count']}회 · 합산손익 {row['pnl']:+,.0f}원 · 평균 {row['average_pnl']:+,.0f}원")
    lines.append("※ 청산 기록은 최근 최대 200건이며, 부분매도는 청산 기록 통계에서는 별도 건, 포지션 단위 통계에서는 trade_id로 합산합니다.")
    lines.append("※ 전략 검토 권고는 같은 포지션의 부분매도를 합산하고, 종료 표본 20회 이상이면서 평균 손익이 음수일 때만 표시합니다. 자동 전략 중단은 하지 않습니다.")
    lines.append("※ MDD 최대 낙폭은 관측 시작 이후 최고자산과 누적 최대 낙폭을 별도 저장해 스냅샷 순환 삭제 후에도 유지합니다. 기능 도입 이전의 과거 낙폭은 복원하지 않습니다.")
    return "\n".join(lines)


def post_stop_reentry_warning(metrics, market, min_samples=3):
    """Return a caution for weak re-entry history; it never blocks an entry."""
    row = metrics.get("post_stop_reentries_by_market", {}).get(market)
    if not row or row["count"] < min_samples:
        return None
    if row["win_rate_pct"] <= 33.333 and row["average_pnl"] < 0:
        return (
            f"주의: {market} 손절 후 재진입 {row['count']}회 중 "
            f"승률 {row['win_rate_pct']:.1f}%, 평균손익 {row['average_pnl']:+,.0f}원. 진입 판단 재검토 권고"
        )
    return None
