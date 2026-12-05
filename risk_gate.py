"""Deterministic entry guardrails shared by paper/live adapters."""
from dataclasses import dataclass
import math


# Strategy excludes fiat-pegged tokens: their price action is not accumulation alpha.
EXCLUDED_ENTRY_MARKETS = frozenset({
    "KRW-USDT", "KRW-USDC", "KRW-RLUSD", "KRW-PYUSD",
    "KRW-USDG", "KRW-EURC", "KRW-JPYC", "KRW-DAI",
    "KRW-TUSD", "KRW-FDUSD", "KRW-USDE",
})


@dataclass
class RiskLimits:
    max_positions: int = 5
    max_position_krw: int = 200_000
    max_daily_loss_krw: int = 30_000
    min_entry_score: int = 80
    min_pattern_score: int = 60


def _finite_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def approve_entry(candidate, cash, open_positions, daily_realized_pnl, limits=None):
    """Fail closed on malformed/non-finite inputs before approving a paper entry."""
    limits = limits or RiskLimits()
    reasons = []

    if not isinstance(candidate, dict):
        candidate = {}
        reasons.append("후보 데이터 형식 오류")
    if not isinstance(open_positions, dict):
        open_positions = {}
        reasons.append("보유 포지션 데이터 형식 오류")

    cash_value = _finite_number(cash)
    daily_pnl = _finite_number(daily_realized_pnl)
    entry_score = _finite_number(candidate.get("entry_score", 0))
    pattern_score = _finite_number(candidate.get("pattern", 0))

    if cash_value is None or cash_value < min(limits.max_position_krw, 5000):
        reasons.append("가용 현금 부족 또는 금액 데이터 오류")
    if daily_pnl is None:
        reasons.append("일일 손익 데이터 오류")
    elif daily_pnl <= -limits.max_daily_loss_krw:
        reasons.append("일일 손실 한도 도달")
    if len(open_positions) >= limits.max_positions:
        reasons.append("최대 보유 종목 수 도달")
    if entry_score is None or entry_score < limits.min_entry_score:
        reasons.append("진입 점수 미달 또는 데이터 오류")
    if pattern_score is None or pattern_score < limits.min_pattern_score:
        reasons.append("패턴 점수 미달 또는 데이터 오류")

    market = candidate.get("market")
    if not isinstance(market, str) or not market.startswith("KRW-"):
        reasons.append("시장 코드 데이터 오류")
    elif market in EXCLUDED_ENTRY_MARKETS:
        reasons.append("전략 제외 시장: 스테이블코인")
    elif market in open_positions:
        reasons.append("이미 보유 중인 종목")

    budget = min(cash_value, limits.max_position_krw) if cash_value is not None and not reasons else 0
    return {"approved": not reasons, "reasons": reasons, "budget": budget}
