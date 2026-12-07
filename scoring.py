"""Single source of truth for live scanner and historical replay scores."""


def score_candidate(volume_ratio, close_position, change_pct, turnover, bullish):
    """Return (pattern_score, entry_score) for a completed-candle candidate."""
    volume_score = min(35, max(0, (volume_ratio - 1) * 10))
    candle_score = close_position * 25

    if 0 <= change_pct <= 3:
        momentum = 20
    elif 3 < change_pct <= 6:
        momentum = 15
    elif -1 <= change_pct < 0:
        momentum = 10
    elif -3 <= change_pct < -1:
        momentum = 5
    else:
        momentum = 0

    money_score = min(20, turnover / 5_000_000_000 * 20)
    pattern = round(volume_score + candle_score + momentum + money_score)

    entry = close_position * 40
    if bullish:
        entry += 30
    if 0 <= change_pct <= 3:
        entry += 30
    elif 3 < change_pct <= 6:
        entry += 20
    elif -3 <= change_pct < 0:
        entry += 10

    return pattern, round(min(100, entry))


def classify_candidate(volume_ratio, close_position, bullish):
    """Match live scanner candidate categories using the completed candle."""
    if volume_ratio >= 2 and close_position >= 0.65 and bullish:
        return "강한 매집 후보"
    if volume_ratio >= 1.5 and close_position >= 0.55 and bullish:
        return "초기 매집 의심 후보"
    if volume_ratio >= 2:
        return "거래량 급증 후보"
    return None
