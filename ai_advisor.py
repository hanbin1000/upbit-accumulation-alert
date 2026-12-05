"""Free, local decision layer. No paid AI/API calls; advisory only."""
from dataclasses import dataclass, asdict

@dataclass
class Opinion:
    action: str
    confidence: int
    reasons: list
    warnings: list

def advise(candidate, market_context=None):
    """Interpret scanner evidence conservatively; never sends orders."""
    market_context = market_context or {}
    reasons, warnings = [], []
    pattern = int(candidate.get("pattern", 0))
    entry = int(candidate.get("entry_score", 0))
    volume = float(candidate.get("ratio", 0))
    change = float(candidate.get("change", 0))
    spread_pct = float(market_context.get("spread_pct", 0))
    market_change = float(market_context.get("market_change_pct", 0))

    if pattern >= 70: reasons.append("매집 패턴 점수가 상대적으로 높음")
    elif pattern < 55: warnings.append("매집 패턴 근거가 약함")
    if volume >= 2: reasons.append("최근 거래량이 평균의 2배 이상")
    else: warnings.append("거래량 증가가 강하지 않음")
    if change > 5: warnings.append("단기 급등 구간일 수 있어 추격매수 위험")
    if change < -3: warnings.append("하락 압력이 남아 있을 수 있음")
    if spread_pct > 0.5: warnings.append("호가 스프레드가 넓음")
    if market_change < -2: warnings.append("시장 전체 흐름이 약함")

    if spread_pct > 1 or market_change < -4 or change > 8:
        action = "REJECT"
    elif pattern >= 70 and entry >= 80 and volume >= 1.7 and change <= 5 and market_change >= -2 and spread_pct <= 0.5:
        action = "BUY"
    else:
        action = "WAIT"

    confidence = min(95, max(10, round(pattern * 0.45 + entry * 0.35 + min(volume, 3) * 7)))
    if warnings: confidence = max(10, confidence - min(30, 5 * len(warnings)))
    return Opinion(action, confidence, reasons, warnings)

def format_opinion(opinion):
    return (f"무료 로컬 분석 의견: {opinion.action} ({opinion.confidence}/100)\n"
            + ("근거: " + ("; ".join(opinion.reasons) or "충분한 근거 없음") + "\n")
            + ("주의: " + ("; ".join(opinion.warnings) if opinion.warnings else "특이 경고 없음")))
