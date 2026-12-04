
import os
import time
import requests
from datetime import datetime, timezone

UPBIT = "https://api.upbit.com/v1"
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

def send_message(message):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print(message)
        return

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(url, data={
        "chat_id": CHAT_ID,
        "text": message
    }, timeout=15)

def get_data(path, params=None):
    response = requests.get(
        UPBIT + path, params=params, timeout=15
    )
    response.raise_for_status()
    return response.json()

def scan():
    markets = get_data("/market/all", {"isDetails": "false"})
    krw = [
        m["market"] for m in markets
        if m["market"].startswith("KRW-")
    ]

    tickers = []
    for i in range(0, len(krw), 100):
        batch = krw[i:i+100]
        tickers += get_data("/ticker", {
            "markets": ",".join(batch)
        })

    tickers.sort(
        key=lambda x: x["acc_trade_price_24h"],
        reverse=True
    )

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
            candles = get_data(
                "/candles/minutes/5",
                {"market": market, "count": 25}
            )

            if len(candles) < 22:
                continue

            # 가장 최근 완성된 5분봉
            last = candles[1]
            previous = candles[2:22]

            avg_volume = sum(
                c["candle_acc_trade_volume"]
                for c in previous
            ) / len(previous)

            volume = last["candle_acc_trade_volume"]
            candle_open = last["opening_price"]
            candle_close = last["trade_price"]
            candle_high = last["high_price"]
            candle_low = last["low_price"]

            if avg_volume <= 0:
                continue

            volume_ratio = volume / avg_volume

            candle_range = candle_high - candle_low
            if candle_range <= 0:
                continue

            close_position = (
                (candle_close - candle_low) / candle_range
            )

            if volume_ratio >= 2 and close_position >= 0.65 and candle_close >= candle_open:
                results.append({
                    "market": market,
                    "price": price,
                    "stop": price * 0.98,
                    "target1": price * 1.03,
                    "target2": price * 1.06,
                    "volume": volume_ratio,
                    "change": change
                })

            time.sleep(0.12)

        except Exception as e:
            print(market, e)
            continue

    results.sort(
        key=lambda x: x["volume"],
        reverse=True
    )

    now = datetime.now(timezone.utc).strftime("%m-%d %H:%M UTC")

    message = f"🔎 업비트 매집 후보 검색\n{now}\n\n"

    if not results:
        message += "현재 조건에 맞는 후보가 없습니다."
    else:
        for coin in results[:5]:
            message += (
                f"🟢 {coin['market']}\n"
                f"현재가: {coin['price']:,.0f}원\n"
                f"가상 진입가: {coin['price']:,.0f}원\n"
                f"손절 기준: {coin['stop']:,.0f}원\n"
                f"1차 목표: {coin['target1']:,.0f}원\n"
                f"2차 목표: {coin['target2']:,.0f}원\n"
                f"거래량 배수: {coin['volume']:.1f}배\n"
                f"24시간 등락률: {coin['change']:.2f}%\n\n"
            )

    send_message(message)

if __name__ == "__main__":
    scan()
