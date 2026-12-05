import json
import os
import time
import requests
from datetime import datetime, timezone, timedelta

UPBIT = "https://api.upbit.com/v1"
TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
STATE_FILE = "paper_state.json"

STARTING_CASH = 1_000_000
MAX_POSITIONS = 5
POSITION_BUDGET = 200_000
MAX_NEW_TRADES_PER_SCAN = 2
ENTRY_SCORE_MIN = 70
PATTERN_SCORE_MIN = 50
COOLDOWN_HOURS = 1


def api(path, params=None):
    r = requests.get(UPBIT + path, params=params, timeout=20)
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
        print("TELEGRAM_ERROR: TELEGRAM_TOKEN 또는 CHAT_ID가 비어 있습니다.")
        print(message)
        raise RuntimeError("텔레그램 환경변수가 설정되지 않았습니다.")

    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    try:
        response = requests.post(
            url,
            data={"chat_id": CHAT_ID, "text": message},
            timeout=20
        )
        print(f"TELEGRAM_HTTP_STATUS: {response.status_code}")
        response.raise_for_status()

        result = response.json()
        if not result.get("ok"):
            description = result.get("description", "알 수 없는 텔레그램 오류")
            print(f"TELEGRAM_ERROR: {description}")
            raise RuntimeError(f"텔레그램 전송 실패: {description}")

        sent = result.get("result", {})
        print(
            "TELEGRAM_SENT: "
            f"chat_id={sent.get('chat', {}).get('id')}, "
            f"message_id={sent.get('message_id')}"
        )
    except requests.RequestException as e:
        print(f"TELEGRAM_REQUEST_ERROR: {type(e).__name__}: {e}")
        raise


def load_state():
    if not os.path.exists(STATE_FILE):
        return {
            "cash": STARTING_CASH,
            "positions": {},
            "closed_trades": [],
            "cooldowns": {},
            "realized_pnl": 0.0,
        }
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        state.setdefault("cash", STARTING_CASH)
        state.setdefault("positions", {})
        state.setdefault("closed_trades", [])
        state.setdefault("cooldowns", {})
        state.setdefault("realized_pnl", 0.0)
        return state
    except (json.JSONDecodeError, OSError):
        raise RuntimeError("paper_state.json을 읽지 못했습니다. 기록을 덮어쓰지 않도록 실행을 중단합니다.")


def save_state(state):
    temp = STATE_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(temp, STATE_FILE)


def scores(ratio, close_pos, change, turnover, bullish):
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

    money = min(20, turnover / 5_000_000_000 * 20)
    pattern = round(volume_score + candle_score + momentum + money)

    entry = close_pos * 40
    if bullish:
        entry += 30
    if 0 <= change <= 3:
        entry += 30
    elif 3 < change <= 6:
        entry += 20
    elif -3 <= change < 0:
        entry += 10

    return pattern, round(min(100, entry))


def record_close(state, market, position, price, reason):
    quantity = position["quantity"]
    proceeds = quantity * price
    cost = position["cost_remaining"]
    pnl = proceeds - cost
    state["cash"] += proceeds
    state["realized_pnl"] += pnl
    state["closed_trades"].append({
        "market": market,
        "entry": position["entry"],
        "exit": price,
        "pnl": round(pnl, 2),
        "reason": reason,
        "closed_at": datetime.now(timezone.utc).isoformat(),
    })
    state["closed_trades"] = state["closed_trades"][-100:]
    state["cooldowns"][market] = datetime.now(timezone.utc).isoformat()


def manage_positions(state, ticker_by_market):
    alerts = []
    for market in list(state["positions"].keys()):
        position = state["positions"][market]
        ticker = ticker_by_market.get(market)
        if not ticker:
            continue

        price = ticker["trade_price"]
        entry = position["entry"]

        if price <= position["stop"]:
            record_close(state, market, position, price, "손절")
            del state["positions"][market]
            alerts.append(
                f"🔴 가상 손절: {market}\n"
                f"진입가 {fmt(entry)}원 → 청산가 {fmt(price)}원"
            )
            continue

        if not position["target1_done"] and price >= position["target1"]:
            sell_qty = position["quantity"] * 0.5
            proceeds = sell_qty * price
            cost = position["cost_remaining"] * 0.5
            pnl = proceeds - cost
            state["cash"] += proceeds
            state["realized_pnl"] += pnl
            position["quantity"] -= sell_qty
            position["cost_remaining"] -= cost
            position["target1_done"] = True
            alerts.append(
                f"🟡 1차 목표 도달: {market}\n"
                f"절반 가상매도 완료 · 매도가 {fmt(price)}원"
            )

        if market in state["positions"] and price >= position["target2"]:
            record_close(state, market, position, price, "2차 목표")
            del state["positions"][market]
            alerts.append(
                f"🟢 2차 목표 도달: {market}\n"
                f"잔여 물량 가상청산 · 청산가 {fmt(price)}원"
            )

    return alerts


def scan():
    state = load_state()
    markets = api("/market/all", {"isDetails": "false"})
    krw = [m["market"] for m in markets if m["market"].startswith("KRW-")]

    tickers = []
    for i in range(0, len(krw), 100):
        tickers += api("/ticker", {"markets": ",".join(krw[i:i + 100])})

    ticker_by_market = {x["market"]: x for x in tickers}
    trade_alerts = manage_positions(state, ticker_by_market)

    tickers.sort(key=lambda x: x["acc_trade_price_24h"], reverse=True)
    groups = {
        "강한 매집 후보": [],
        "초기 매집 의심 후보": [],
        "거래량 급증 후보": [],
    }

    for coin in tickers[:30]:
        market = coin["market"]
        price = coin["trade_price"]
        turnover = coin["acc_trade_price_24h"]
        change = coin["signed_change_rate"] * 100

        if turnover < 1_000_000_000 or change < -5 or change > 10:
            continue

        try:
            candles = api("/candles/minutes/5", {"market": market, "count": 25})
            if len(candles) < 22:
                continue

            # candles[0] is the currently forming candle; use the last closed candle.
            last = candles[1]
            previous = candles[2:22]
            avg = sum(c["candle_acc_trade_volume"] for c in previous) / len(previous)
            if avg <= 0:
                continue

            ratio = last["candle_acc_trade_volume"] / avg
            opened = last["opening_price"]
            closed = last["trade_price"]
            high = last["high_price"]
            low = last["low_price"]
            if high <= low:
                continue

            close_pos = (closed - low) / (high - low)
            bullish = closed > opened
            if ratio < 1.5:
                continue

            pattern, entry_score = scores(ratio, close_pos, change, turnover, bullish)

            if ratio >= 2 and close_pos >= 0.65 and bullish:
                category = "강한 매집 후보"
            elif ratio >= 1.5 and close_pos >= 0.55 and bullish:
                category = "초기 매집 의심 후보"
            elif ratio >= 2:
                category = "거래량 급증 후보"
            else:
                continue

            groups[category].append({
                "market": market,
                "price": price,
                "stop": price * 0.98,
                "target1": price * 1.03,
                "target2": price * 1.06,
                "ratio": ratio,
                "change": change,
                "pattern": pattern,
                "entry_score": entry_score,
            })
            time.sleep(0.12)
        except Exception as e:
            print(market, str(e))
            time.sleep(0.2)

    for coins in groups.values():
        coins.sort(key=lambda x: x["pattern"], reverse=True)

    # Open paper positions only for stronger candidates; never place real orders.
    new_trades = []
    now = datetime.now(timezone.utc)
    candidates = groups["강한 매집 후보"] + groups["초기 매집 의심 후보"]
    candidates.sort(key=lambda x: (x["entry_score"], x["pattern"]), reverse=True)

    for c in candidates:
        market = c["market"]
        if len(new_trades) >= MAX_NEW_TRADES_PER_SCAN:
            break
        if len(state["positions"]) >= MAX_POSITIONS:
            break
        if market in state["positions"]:
            continue
        if c["entry_score"] < ENTRY_SCORE_MIN or c["pattern"] < PATTERN_SCORE_MIN:
            continue

        last_exit = state["cooldowns"].get(market)
        if last_exit:
            try:
                if now - datetime.fromisoformat(last_exit) < timedelta(hours=COOLDOWN_HOURS):
                    continue
            except ValueError:
                pass

        budget = min(POSITION_BUDGET, state["cash"])
        if budget < 5_000:
            break

        entry = c["price"]
        quantity = budget / entry
        position = {
            "entry": entry,
            "quantity": quantity,
            "cost_remaining": budget,
            "stop": entry * 0.98,
            "target1": entry * 1.03,
            "target2": entry * 1.06,
            "target1_done": False,
            "opened_at": now.isoformat(),
            "pattern": c["pattern"],
            "entry_score": c["entry_score"],
        }
        state["cash"] -= budget
        state["positions"][market] = position
        new_trades.append((market, position))

    save_state(state)

    now_text = datetime.now(timezone.utc).strftime("%m-%d %H:%M UTC")
    message = f"🔎 업비트 매집 검색 + 가상매매\n{now_text}\n\n"

    for category, coins in groups.items():
        message += f"【{category}】\n"
        if not coins:
            message += "현재 후보 없음\n\n"
            continue
        for c in coins[:3]:
            message += (
                f"\n🟢 {c['market']}\n"
                f"매집 패턴 점수: {c['pattern']}/100\n"
                f"진입 조건 점수: {c['entry_score']}/100\n"
                f"현재가/참고 진입가: {fmt(c['price'])}원\n"
                f"손절 기준: {fmt(c['stop'])}원\n"
                f"1차 목표: {fmt(c['target1'])}원\n"
                f"2차 목표: {fmt(c['target2'])}원\n"
                f"거래량 배수: {c['ratio']:.1f}배\n"
                f"24시간 등락률: {c['change']:.2f}%\n"
            )
        message += "\n"

    if new_trades:
        message += "【신규 가상매수】\n"
        for market, p in new_trades:
            message += (
                f"{market} · 진입 {fmt(p['entry'])}원 · "
                f"손절 {fmt(p['stop'])}원 · "
                f"목표 {fmt(p['target1'])}/{fmt(p['target2'])}원\n"
            )
        message += "\n"

    if trade_alerts:
        message += "【가상매매 청산 알림】\n" + "\n".join(trade_alerts) + "\n\n"

    unrealized = 0.0
    for market, p in state["positions"].items():
        ticker = ticker_by_market.get(market)
        if ticker:
            unrealized += p["quantity"] * ticker["trade_price"] - p["cost_remaining"]

    equity_value = state["cash"]
    for market, p in state["positions"].items():
        current = ticker_by_market.get(market, {}).get("trade_price", p["entry"])
        equity_value += p["quantity"] * current

    message += (
        "【가상계좌 현황】\\n"
        f"가상 현금: {fmt(state['cash'])}원\\n"
        f"보유 종목: {len(state['positions'])}/{MAX_POSITIONS}\\n"
        f"실현 손익: {state['realized_pnl']:+,.0f}원\\n"
        f"미실현 손익: {unrealized:+,.0f}원\\n"
        f"총 평가금액: {equity_value:,.0f}원\\n\\n"
        "※ 규칙 기반 모의매매이며 실제 매수·매도 주문은 하지 않습니다.\\n"
        "※ 수수료·슬리피지는 아직 반영하지 않은 연습용 결과입니다."
    )

    send(message)


if __name__ == "__main__":
    scan()
