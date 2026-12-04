

import os
import time
import requests
from datetime import datetime, timezone

UPBIT = "https://api.upbit.com/v1"
TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

def api(path, params=None):
    r = requests.get(UPBIT + path, params=params, timeout=15)
    r.raise_for_status()
    return r.json()

def fmt(price):
    if price >= 100:
        return f"{price:,.0f}"
    if price >= 10:
        return f"{price:,.1f}"
    if price >= 1:
        return f"{price:,.3f}"
    if price >= 0.1:
        return f"{price:,.4f}"
    return f"{price:,.6f}"

def send(message):
    if not TOKEN or not CHAT_ID:
        print(message)
        return
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    r = requests.post(url, data={
        "chat_id": CHAT_ID,
        "text": message
    }, timeout=15)
    r.raise_for_status()

def score_coin(ratio, close_pos, change, turnover,
               opened, closed):
    volume_score = min(35, max(0, (ratio - 1) * 10))
    candle_score = close_pos * 25

    if 0 <= change <= 3:
        momentum_score = 20
    elif 3 < change <= 6:
        momentum_score = 15
    elif -1 <= change < 0:
        momentum_score = 10
    elif -3 <= change < -1:
        momentum_score = 5
    else:
        momentum_score = 0

    money_score = min(20, turnover / 5_000_000_000 * 20)
    pattern = round(volume_score + candle_score +
                    momentum_score + money_score)

    entry = close_pos * 40
    if closed > opened:
        entry += 30
    if 0 <= change <= 3:
        entry += 30
    elif 3 < change <= 6:
        entry += 20
    elif -3 <= change < 0:
        entry += 10

    return pattern, round(min(100, entry))

def scan():
    markets = api("/market/all", {"isDetails": "false"})
    krw = [m["market"] for m in markets
           if m["market"].startswith("KRW-")]

    tickers = []
    for i in range(0, len(krw), 100):
        tickers += api("/ticker", {
            "markets": ",".join(krw[i:i+100])
        })

    tickers.sort(key=lambda x: x["acc_trade_price_24h"],
                 reverse=True)

    results = []

    for coin in tickers[:30]:
        market = coin["market"]
        price = coin["trade_price"]
        turnover = coin["acc_trade_price_24h"]
        change = coin["signed_change_rate"] * 100

        if turnover < 1_000_000_000:
            continue
        if change < -3 or change > 8:
            continue

        try:
            candles = api("/candles/minutes/5", {
                "market": market, "count": 25
            })
            if len(candles) < 22:
                continue

            last = candles[1]
            previous = candles[2:22]
            avg = sum(c["candle_acc_trade_volume"]
                      for c in previous) / len(previous)

            volume = last["candle_acc_trade_volume"]
            if avg <= 0:
                continue

            ratio = volume / avg
            opened = last["opening_price"]
            closed = last["trade_price"]
            high = last["high_price"]
            low = last["low_price"]

            if high <= low:
                continue

            close_pos = (closed - low) / (high - low)

            if ratio < 1.5 or close_pos < 0.55:
                continue
            if closed <= opened:
                continue

            pattern, entry = score_coin(
                ratio, close_pos, change, turnover,
                opened, closed
            )

            results.append({
                "market": market,
                "price": price,
                "stop": price * 0.98,
                "target1": price * 1.03,
                "target2": price * 1.06,
                "ratio": ratio,
                "change": change,
                "pattern": pattern,
                "entry": entry
            })
            time.sleep(0.12)

        except Exception as e:
            print(market, str(e))
            time.sleep(0.2)

    results.sort(key=lambda x: x["pattern"], reverse=True)
    now = datetime.now(timezone.utc).strftime("%m-%d %H:%M UTC")

    message = f"🔎 업비트 매집 후보 분석\n{now}\n\n"

    if not results:
        message += "현재 조건에 맞는 후보가 없습니다."
    else:
        for c in results[:5]:
            if c["pattern"] >= 80:
                grade = "강한 관심"
            elif c["pattern"] >= 65:
                grade = "관심"
            else:
                grade = "관찰"

            message += (
                f"🟢 {c['market']} [{grade}]\n"
                f"매집 패턴 점수: {c['pattern']}/100\n"
                f"진입 조건 점수: {c['entry']}/100\n"
                f"현재가: {fmt(c['price'])}원\n"
                f"가상 진입가: {fmt(c['price'])}원\n"
                f"손절 기준: {fmt(c['stop'])}원\n"
                f"1차 목표: {fmt(c['target1'])}원\n"
                f"2차 목표: {fmt(c['target2'])}원\n"
                f"거래량 배수: {c['ratio']:.1f}배\n"
                f"24시간 등락률: {c['change']:.2f}%\n\n"
            )

    message += (
        "※ 점수는 규칙 기반 참고값이며 매집 확정이나 "
        "실제 매수 확률이 아닙니다.\n"
        "※ 가상 매매 전용이며 실제 주문은 하지 않습니다."
    )
    send(message)

if __name__ == "__main__":
    scan()
