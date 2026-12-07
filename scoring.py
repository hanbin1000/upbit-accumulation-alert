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
