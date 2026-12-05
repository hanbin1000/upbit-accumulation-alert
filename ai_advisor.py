"""Free, local decision layer. No paid AI/API calls; advisory only."""
from dataclasses import dataclass


EXCLUDED_REGIME_MARKETS = {
    "KRW-USDT", "KRW-USDC", "KRW-RLUSD", "KRW-PYUSD",
    "KRW-USDG", "KRW-EURC", "KRW-JPYC", "KRW-DAI",
    "KRW-TUSD", "KRW-FDUSD", "KRW-USDE",
}


@dataclass
class Opinion:
    action: str
    confidence: int
    reasons: list
    warnings: list


def classify_market_regime(tickers, sample_limit=10):
    """Classify broad KRW-market risk from liquid-market breadth and BTC 24h change."""
    liquid = []
    for item in tickers or []:
        market = item.get("market", "")
        if not market.startswith("KRW-") or market in EXCLUDED_REGIME_MARKETS:
            continue
        try:
            change = float(item["signed_change_rate"]) * 100
            turnover = float(item.get("acc_trade_price_24h", 0))
        except (KeyError, TypeError, ValueError):
            continue
        liquid.append({"market": market, "change": change, "turnover": turnover})

    liquid.sort(key=lambda row: row["turnover"], reverse=True)
    sample = liquid[:max(1, int(sample_limit))]
    if len(sample) < 5:
        return {
            "level": "데이터부족",
            "average_change_pct": 0.0,
            "negative_ratio_pct": 0.0,
            "btc_change_pct": None,
            "reason": "유효한 원화시장 표본이 5개 미만이라 위험도 판단을 보류",
        }

    average = sum(row["change"] for row in sample) / len(sample)
    negative_ratio = sum(row["change"] < 0 for row in sample) / len(sample) * 100
    btc = next((row["change"] for row in sample if row["market"] == "KRW-BTC"), None)

    if btc is not None and btc <= -4.0:
        level = "고위험"
        reason = "비트코인 24시간 급락: 신규 진입 방어"
    elif average <= -3.0 or (negative_ratio >= 80 and average <= -1.2):
        level = "고위험"
        reason = "원화시장 평균 급락 또는 하락 종목 쏠림이 강함"
    elif average <= -0.8 or negative_ratio >= 65 or (btc is not None and btc <= -2.0):
        level = "주의"
        reason = "시장 상승 탄력이 약하거나 하락 종목 비중이 높음"
    else:
        level = "정상"
        reason = "상위 거래대금 시장의 하락 쏠림이 제한적"
    return {
        "level": level,
        "average_change_pct": round(average, 3),
        "negative_ratio_pct": round(negative_ratio, 1),
        "btc_change_pct": round(btc, 3) if btc is not None else None,
        "reason": reason,
    }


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
    market_regime = market_context.get("market_regime", "데이터부족")
    mtf = market_context.get("multi_timeframe", {})
    mtf_bias = mtf.get("bias", "데이터 부족")

    if pattern >= 70: reasons.append("매집 패턴 점수가 상대적으로 높음")
    elif pattern < 55: warnings.append("매집 패턴 근거가 약함")
    if volume >= 2: reasons.append("최근 거래량이 평균의 2배 이상")
    else: warnings.append("거래량 증가가 강하지 않음")
    if change > 5: warnings.append("단기 급등 구간일 수 있어 추격매수 위험")
    if change < -3: warnings.append("하락 압력이 남아 있을 수 있음")
    if spread_pct > 0.5: warnings.append("호가 스프레드가 넓음")
    if market_change < -2: warnings.append("시장 전체 흐름이 약함")
    if market_regime == "고위험":
        warnings.append("시장 전체 위험도 고위험: 신규 진입 판단을 특히 보수적으로 검토")
    elif market_regime == "주의":
        warnings.append("시장 전체 위험도 주의: 변동성 확대 가능성")
    elif market_regime == "데이터부족":
        warnings.append("시장 위험도 데이터 부족: 전체 흐름 확인 불가")
    if mtf_bias == "하락 우세":
        warnings.append("비트코인 약 1시간·6시간·24시간 추세가 모두 하락: 알트코인 신규 진입 차단")
    elif mtf_bias == "중립·혼조":
        warnings.append("비트코인 시간대별 방향이 엇갈림: 추세 확인 필요")
    elif mtf_bias == "데이터 부족":
        warnings.append("비트코인 다중 시간대 추세 데이터 부족")

    if spread_pct > 1 or market_change < -4 or change > 8:
        action = "REJECT"
    elif market_regime == "고위험" or mtf_bias == "하락 우세":
        # In a broad selloff or fully aligned BTC downtrend, do not open
        # fresh positions merely because an individual coin scores well.
        action = "WAIT"
    elif market_regime == "데이터부족" or mtf_bias == "데이터 부족":
        # Missing market-wide or BTC trend evidence is not a neutral signal.
        action = "WAIT"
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


def analyze_multi_timeframe_trend(candles_by_interval):
    """Analyze BTC closed-candle momentum over roughly 1h, 6h and 24h.

    Input arrays use Upbit's newest-first order. Index 0 is the forming candle,
    so only closed candles are used. The result feeds the mandatory entry gate.
    """
    windows = {"5m": 12, "1h": 6, "4h": 6}
    results = {}
    for interval, lookback in windows.items():
        candles = (candles_by_interval or {}).get(interval) or []
        if len(candles) < lookback + 2:
            results[interval] = {"trend": "데이터부족", "change_pct": None}
            continue
        try:
            latest = float(candles[1]["trade_price"])
            reference = float(candles[lookback + 1]["trade_price"])
            if latest <= 0 or reference <= 0:
                raise ValueError("non-positive close")
            change = (latest / reference - 1) * 100
            trend = "상승" if change >= 0.3 else "하락" if change <= -0.3 else "횡보"
            results[interval] = {"trend": trend, "change_pct": round(change, 3)}
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            results[interval] = {"trend": "데이터부족", "change_pct": None}

    trends = [results[key]["trend"] for key in windows]
    if all(value == "상승" for value in trends):
        alignment, bias = "상승 정렬", "상승 우세"
    elif all(value == "하락" for value in trends):
        alignment, bias = "하락 정렬", "하락 우세"
    elif "데이터부족" in trends:
        alignment, bias = "판단 보류", "데이터 부족"
    else:
        alignment, bias = "방향 혼조", "중립·혼조"
    return {"intervals": results, "alignment": alignment, "bias": bias}


def calculate_dynamic_risk_profile(market_regime, multi_timeframe):
    """Return a conservative paper-position multiplier from market and BTC trends."""
    regime = (market_regime or {}).get("level", "데이터부족")
    bias = (multi_timeframe or {}).get("bias", "데이터 부족")

    if regime == "고위험" or bias == "하락 우세":
        level, multiplier, reason = "방어", 0.50, "시장 고위험 또는 비트코인 다중 시간대 하락"
    elif regime == "주의" or bias == "중립·혼조":
        level, multiplier, reason = "보수", 0.75, "시장 위험 주의 또는 비트코인 시간대 혼조"
    elif regime == "데이터부족" or bias == "데이터 부족":
        level, multiplier, reason = "자료부족", 0.70, "시장 또는 비트코인 추세 자료 부족"
    elif bias == "상승 우세":
        level, multiplier, reason = "기본", 1.00, "시장 정상 및 비트코인 상승 정렬"
    else:
        level, multiplier, reason = "완화", 0.85, "뚜렷한 상승 정렬이 없어 기본 예산 축소"

    return {"level": level, "multiplier": multiplier, "reason": reason}
