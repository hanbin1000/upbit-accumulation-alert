import json
import os
import time
from datetime import datetime

import requests

UPBIT = "https://api.upbit.com/v1"
TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = str(os.getenv("CHAT_ID", ""))
STATE_FILE = "paper_state.json"
PENDING_TTL_SECONDS = 30 * 60
REJECT_COOLDOWN_SECONDS = 60 * 60
HTTP = requests.Session()


def now_text():
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def api(path, params=None):
    response = HTTP.get(UPBIT + path, params=params, timeout=20)
    response.raise_for_status()
    return response.json()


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


def load_state():
    if not os.path.exists(STATE_FILE):
        return {"pending": {}, "positions": {}, "closed": [], "rejected": {}, "update_offset": 0}
    with open(STATE_FILE, encoding="utf-8") as file:
        state = json.load(file)
    for key, default in (("pending", {}), ("positions", {}), ("closed", []), ("rejected", {}), ("update_offset", 0)):
        state.setdefault(key, default)
    return state


def save_state(state):
    # Atomic replace prevents a runner interruption from leaving truncated JSON.
    temporary = STATE_FILE + ".tmp"
    with open(temporary, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, STATE_FILE)


def telegram(method, data=None):
    if not TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN secret is missing")
    response = HTTP.post(f"https://api.telegram.org/bot{TOKEN}/{method}", data=data or {}, timeout=20)
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError(f"Telegram API error: {result}")
    return result.get("result")


def send(message):
    if TOKEN and CHAT_ID:
        telegram("sendMessage", {"chat_id": CHAT_ID, "text": message})
    else:
        print(message)


def score_candidate(candles, ticker):
    # Use the most recent completed 5-minute candle, not the still-forming candle.
    if len(candles) < 22:
        return None
    last, previous = candles[1], candles[2:22]
    average = sum(c["candle_acc_trade_volume"] for c in previous) / len(previous)
    if average <= 0:
        return None
    ratio = last["candle_acc_trade_volume"] / average
    opened, closed = last["opening_price"], last["trade_price"]
    high, low = last["high_price"], last["low_price"]
    if high <= low or ratio < 1.5:
        return None
    close_pos = (closed - low) / (high - low)
    change = ticker["signed_change_rate"] * 100
    turnover = ticker["acc_trade_price_24h"]
    bullish = closed > opened

    volume_score = min(35, max(0, (ratio - 1) * 10))
    candle_score = close_pos * 25
    if 0 <= change <= 3:
        momentum = 20
    elif 3 < change <= 6:
        momentum = 15
    elif -1 <= change < 0:
        momentum = 10
    elif -3 <= change < -1:
        momentum = 5
    else:
        momentum = 0
    money_score = min(20, turnover / 5_000_000_000 * 20)
    score = round(volume_score + candle_score + momentum + money_score)

    if ratio >= 2 and close_pos >= 0.65 and bullish:
        category = "강한 거래량 동반 상승 후보"
    elif ratio >= 1.5 and close_pos >= 0.55 and bullish:
        category = "초기 관심 후보"
    elif ratio >= 2:
        category = "거래량 급증(변동성 주의)"
    else:
        return None

    return {
        "market": ticker["market"], "price": ticker["trade_price"],
        "stop_pct": 0.02, "target1_pct": 0.03, "target2_pct": 0.06,
        "ratio": round(ratio, 2), "change": round(change, 2),
        "score": score, "category": category, "created_at": now_text(), "created_ts": time.time(),
    }


def scan_candidates():
    markets = api("/market/all", {"isDetails": "true"})
    # Upbit marks caution markets in the detailed market list.
    krw = [
        m["market"] for m in markets
        if m["market"].startswith("KRW-") and m.get("market_warning", "NONE") != "CAUTION"
    ]
    tickers = []
    for start in range(0, len(krw), 100):
        tickers.extend(api("/ticker", {"markets": ",".join(krw[start:start + 100])}))
        time.sleep(0.1)
    tickers.sort(key=lambda item: item["acc_trade_price_24h"], reverse=True)

    found = []
    for ticker in tickers[:30]:
        if ticker["acc_trade_price_24h"] < 100_000_000:
            continue
        change = ticker["signed_change_rate"] * 100
        if change < -5 or change > 10:
            continue
        try:
            candles = api("/candles/minutes/5", {"market": ticker["market"], "count": 25})
            candidate = score_candidate(candles, ticker)
            if candidate:
                found.append(candidate)
            time.sleep(0.15)
        except requests.RequestException as error:
            print(f"candle API error {ticker['market']}: {error}")
    found.sort(key=lambda item: item["score"], reverse=True)
    return found[:8]


def summarize_closed(closed):
    returns = [float(item.get("return_pct", 0.0)) for item in closed]
    wins = [value for value in returns if value > 0]
    losses = [value for value in returns if value < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    count = len(returns)
    return {
        "count": count, "wins": len(wins), "losses": len(losses),
        "win_rate": (len(wins) / count * 100) if count else 0.0,
        "average_return": (sum(returns) / count) if count else 0.0,
        "sum_return": sum(returns),
        "profit_factor": (gross_profit / gross_loss) if gross_loss else (float("inf") if gross_profit else 0.0),
    }


def format_stats(closed):
    stats = summarize_closed(closed)
    factor = "∞" if stats["profit_factor"] == float("inf") else f'{stats["profit_factor"]:.2f}'
    return (
        "📈 가상매매 성과 통계\n"
        f'종료 거래: {stats["count"]}건 | 승: {stats["wins"]} | 패: {stats["losses"]}\n'
        f'승률: {stats["win_rate"]:.1f}%\n'
        f'거래당 평균 수익률: {stats["average_return"]:+.2f}%\n'
        f'거래 수익률 단순합: {stats["sum_return"]:+.2f}%\n'
        f'수익/손실 비율(PF): {factor}\n'
        "※ 수수료·슬리피지 미반영, 실계좌 수익률이 아닌 가상 거래 기록 기준"
    )

def process_commands(state):
    if not TOKEN or not CHAT_ID:
        return
    updates = telegram("getUpdates", {
        "offset": state.get("update_offset", 0) + 1,
        "timeout": 0,
        "allowed_updates": json.dumps(["message"]),
    })
    for update in updates:
        state["update_offset"] = max(state.get("update_offset", 0), update["update_id"])
        message = update.get("message", {})
        if str(message.get("chat", {}).get("id", "")) != CHAT_ID:
            continue
        parts = (message.get("text") or "").strip().split()
        if not parts:
            continue
        command = parts[0].split("@")[0].lower()

        if command in ("/start", "/help"):
            send("가상매매 명령어\n/approve KRW-BTC : 가상매수 승인\n/reject KRW-BTC : 후보 제외\n/status : 현황\n/stats : 성과 통계\n/close KRW-BTC : 가상포지션 종료\n실제 주문은 실행하지 않습니다.")
        elif command == "/approve" and len(parts) > 1:
            market = parts[1].upper()
            candidate = state["pending"].get(market)
            if not candidate:
                send(f"{market}: 승인 대기 후보가 없습니다.")
                continue
            created_ts = float(candidate.get("created_ts", time.time()))
            if time.time() - created_ts > PENDING_TTL_SECONDS:
                state["pending"].pop(market, None)
                send(f"{market}: 후보 유효시간(30분)이 지나 승인할 수 없습니다.")
                continue
            if market in state["positions"]:
                send(f"{market}: 이미 가상 보유 중입니다.")
                continue
            entry = api("/ticker", {"markets": market})[0]["trade_price"]
            pos = {
                "market": market, "entry": entry, "remaining": 1.0,
                "stop": entry * (1 - candidate["stop_pct"]),
                "target1": entry * (1 + candidate["target1_pct"]),
                "target2": entry * (1 + candidate["target2_pct"]),
                "target1_done": False, "realized_pct": 0.0, "opened_at": now_text(),
            }
            state["positions"][market] = pos
            state["pending"].pop(market, None)
            send(f"🧪 가상매수 승인: {market}\n진입가 {fmt(entry)}원\n손절 {fmt(pos['stop'])}원\n1차 {fmt(pos['target1'])}원 (50% 익절)\n2차 {fmt(pos['target2'])}원 (잔량 종료)\n실제 주문 없음")
        elif command == "/reject" and len(parts) > 1:
            market = parts[1].upper()
            removed = state["pending"].pop(market, None)
            if removed:
                state.setdefault("rejected", {})[market] = time.time() + REJECT_COOLDOWN_SECONDS
            send(f"{market}: {'후보 제외 완료(1시간 재등장 방지)' if removed else '대기 후보 없음'}")
        elif command == "/close" and len(parts) > 1:
            market = parts[1].upper()
            pos = state["positions"].pop(market, None)
            if not pos:
                send(f"{market}: 보유 가상포지션이 없습니다.")
                continue
            price = api("/ticker", {"markets": market})[0]["trade_price"]
            ret = pos["realized_pct"] + pos["remaining"] * ((price / pos["entry"]) - 1) * 100
            state["closed"].append({**pos, "exit": price, "return_pct": ret, "closed_at": now_text(), "reason": "manual"})
            send(f"가상 종료 {market}\n종료가 {fmt(price)}원\n포지션 수익률 {ret:+.2f}%")
        elif command == "/stats":
            send(format_stats(state["closed"]))
        elif command == "/status":
            lines = ["📊 가상매매 현황"]
            for market, pos in state["positions"].items():
                lines.append(f"{market}: 진입 {fmt(pos['entry'])} / 손절 {fmt(pos['stop'])} / 1차 {fmt(pos['target1'])} / 2차 {fmt(pos['target2'])}")
            if not state["positions"]:
                lines.append("보유 포지션 없음")
            wins = sum(1 for item in state["closed"] if item["return_pct"] > 0)
            losses = len(state["closed"]) - wins
            lines.append(f"종료 {len(state['closed'])}건 | 승 {wins} | 패 {losses}")
            lines.append("승인 대기: " + (", ".join(state["pending"]) or "없음"))
            send("\n".join(lines))


def monitor_positions(state):
    for market, pos in list(state["positions"].items()):
        try:
            price = api("/ticker", {"markets": market})[0]["trade_price"]
        except requests.RequestException as error:
            print(f"ticker error {market}: {error}")
            continue
        if price <= pos["stop"]:
            ret = pos["realized_pct"] + pos["remaining"] * ((price / pos["entry"]) - 1) * 100
            state["closed"].append({**pos, "exit": price, "return_pct": ret, "closed_at": now_text(), "reason": "stop"})
            del state["positions"][market]
            send(f"🛑 가상 손절 {market}\n현재가 {fmt(price)}원\n포지션 수익률 {ret:+.2f}%")
        elif price >= pos["target2"]:
            ret = pos["realized_pct"] + pos["remaining"] * ((price / pos["entry"]) - 1) * 100
            state["closed"].append({**pos, "exit": price, "return_pct": ret, "closed_at": now_text(), "reason": "target2"})
            del state["positions"][market]
            send(f"🎯 가상 2차 목표 {market}\n종료가 {fmt(price)}원\n포지션 수익률 {ret:+.2f}%")
        elif price >= pos["target1"] and not pos["target1_done"]:
            pos["target1_done"] = True
            pos["remaining"] = 0.5
            pos["realized_pct"] = 0.5 * ((price / pos["entry"]) - 1) * 100
            send(f"🎯 가상 1차 목표 {market}\n현재가 {fmt(price)}원\n수량 50% 가상 익절, 잔량은 2차/손절 감시")


def publish_candidates(state, candidates):
    now = time.time()
    pending = state.setdefault("pending", {})
    rejected = state.setdefault("rejected", {})

    # Remove expired approvals and expired rejection cooldowns.
    pending = {
        market: item for market, item in pending.items()
        if market not in state["positions"]
        and now - float(item.get("created_ts", now)) <= PENDING_TTL_SECONDS
    }
    rejected = {
        market: until for market, until in rejected.items()
        if float(until) > now
    }

    # Refresh newly detected candidates without discarding still-valid older ones.
    for item in candidates:
        market = item["market"]
        if market in state["positions"] or market in rejected:
            continue
        if market in pending:
            item["created_ts"] = float(pending[market].get("created_ts", now))
        else:
            item.setdefault("created_ts", now)
        pending[market] = item

    state["pending"] = pending
    state["rejected"] = rejected
    lines = [f"🔎 업비트 가상매매 스캐너 | {now_text()}"]
    if not state["pending"]:
        lines.append("현재 승인 대기 후보 없음")
    for item in sorted(state["pending"].values(), key=lambda value: value.get("score", 0), reverse=True):
        market = item["market"]
        lines.append(
            f"\n{item['category']} | {market}\n점수 {item['score']}/100 | 5분 거래량 {item['ratio']}배\n"
            f"현재가 {fmt(item['price'])}원 | 24시간 {item['change']:+.2f}%\n"
            f"승인: /approve {market} | 제외: /reject {market}"
        )
    lines.extend(["", "※ 점수는 규칙 기반 참고값이며 실제 매집/수익을 보장하지 않습니다.", "※ 가상매매 전용이며 실제 주문은 실행하지 않습니다."])
    send("\n".join(lines))


def main():
    state = load_state()
    process_commands(state)
    monitor_positions(state)
    publish_candidates(state, scan_candidates())
    save_state(state)


if __name__ == "__main__":
    main()
