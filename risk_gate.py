"""Deterministic entry guardrails shared by paper/live adapters."""
from dataclasses import dataclass

@dataclass
class RiskLimits:
    max_positions: int = 5
    max_position_krw: int = 200_000
    max_daily_loss_krw: int = 30_000
    min_entry_score: int = 80
    min_pattern_score: int = 60

def approve_entry(candidate, cash, open_positions, daily_realized_pnl, limits=None):
    limits = limits or RiskLimits()
    reasons = []
    if len(open_positions) >= limits.max_positions: reasons.append("최대 보유 종목 수 도달")
    if cash < min(limits.max_position_krw, 5000): reasons.append("가용 현금 부족")
    if daily_realized_pnl <= -limits.max_daily_loss_krw: reasons.append("일일 손실 한도 도달")
    if int(candidate.get("entry_score", 0)) < limits.min_entry_score: reasons.append("진입 점수 미달")
    if int(candidate.get("pattern", 0)) < limits.min_pattern_score: reasons.append("패턴 점수 미달")
    if candidate.get("market") in open_positions: reasons.append("이미 보유 중인 종목")
    return {"approved": not reasons, "reasons": reasons,
            "budget": min(cash, limits.max_position_krw) if not reasons else 0}
