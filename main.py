import copy
import json
import math
import os
import re
import time
import requests
from datetime import datetime, timezone, timedelta

from ai_advisor import advise, format_opinion, classify_market_regime, analyze_multi_timeframe_trend, calculate_dynamic_risk_profile
from risk_gate import approve_entry, RiskLimits, count_consecutive_losing_lifecycles
from execution import PaperBroker
from performance import mark_to_market, calculate_metrics, record_equity_snapshot, format_metrics, post_stop_reentry_warning
from periodic_reports import collect_periodic_reports
from shadow_portfolio import create_shadow_accounts, manage_shadow_accounts, mirror_shadow_entries, record_shadow_snapshots, format_shadow_comparison, seed_shadow_accounts_from_primary
from approval_queue import create_pending_approval, expire_pending_approvals
from telegram_approval import process_telegram_updates
from scoring import classify_candidate, score_candidate as shared_score_candidate
from scan_audit import append_scan_audit, build_scan_audit_record

# Upbit accumulation scanner v2
# Paper trading only: this program NEVER places real orders.

UPBIT = "https://api.upbit.com/v1"
TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
STATE_FILE = "paper_state_v3.json"
KST = timezone(timedelta(hours=9))

STARTING_CASH = 1_000_000
MAX_POSITIONS = 5
POSITION_BUDGET = 200_000
MAX_NEW_TRADES_PER_SCAN = 2
ENTRY_SCORE_MIN = 80
PATTERN_SCORE_MIN = 60
RISK_LIMITS = RiskLimits(
    max_positions=MAX_POSITIONS,
    max_position_krw=POSITION_BUDGET,
    min_entry_score=ENTRY_SCORE_MIN,
    min_pattern_score=PATTERN_SCORE_MIN,
    max_consecutive_losses=3,
)
COOLDOWN_HOURS = 1
SCAN_LIMIT = 30
MIN_TURNOVER = 1_000_000_000

# Stablecoin markets are excluded from accumulation entries: their price action
# is primarily a fiat peg / FX premium signal, not the volatility this strategy targets.
EXCLUDED_MARKETS = frozenset({
    "KRW-USDT", "KRW-USDC", "KRW-RLUSD", "KRW-PYUSD",
    "KRW-USDG", "KRW-EURC", "KRW-JPYC", "KRW-DAI",
    "KRW-TUSD", "KRW-FDUSD", "KRW-USDE", "KRW-USDS", "KRW-USD1",
})


def is_candidate_market(market):
    return market not in EXCLUDED_MARKETS

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Upbit-Paper-Scanner/2.0"})
PAPER_BROKER = PaperBroker(fee_rate=0.0005, slippage_rate=0.001)


def now_utc():
    return datetime.now(timezone.utc)


def market_cooldown_active(last_exit, now=None, cooldown_hours=COOLDOWN_HOURS):
    """Fail closed when a prior-exit timestamp exists but cannot be trusted."""
    if not last_exit:
        return False
    now = now or now_utc()
    try:
        exited_at = datetime.fromisoformat(last_exit)
        if exited_at.tzinfo is None or exited_at.utcoffset() is None:
            return True
        return now - exited_at < timedelta(hours=cooldown_hours)
    except (TypeError, ValueError, OverflowError):
        return True


def api(path, params=None, retries=3):
    url = UPBIT + path
    for attempt in range(retries):
        try:
            response = SESSION.get(url, params=params, timeout=20)
            if response.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            response.raise_for_status()
            return response.json()
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"Upbit API 요청 실패: {path}")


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
        raise RuntimeError("TELEGRAM_TOKEN 또는 CHAT_ID가 GitHub Secrets에 없습니다.")

    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    # Telegram text messages are limited to 4096 characters.
    chunks = []
    while len(message) > 3900:
        cut = message.rfind("\n", 0, 3900)
        if cut < 1000:
            cut = 3900
        chunks.append(message[:cut])
        message = message[cut:].lstrip("\n")
    chunks.append(message)

    for part in chunks:
        response = SESSION.post(
            url,
            data={"chat_id": CHAT_ID, "text": part},
            timeout=20
        )
        response.raise_for_status()
        result = response.json()
        if not result.get("ok"):
            raise RuntimeError("텔레그램 전송 실패: " + result.get("description", "unknown"))
        print("TELEGRAM_SENT message_id=" + str(result.get("result", {}).get("message_id")))


def poll_telegram_approval_callbacks(state):
    """Poll Telegram callbacks; persist the update offset before acknowledging."""
    if not TOKEN or not CHAT_ID:
        print("APPROVAL_POLL_BLOCKED: Telegram secrets unavailable")
        return
    response = SESSION.get(
        f"https://api.telegram.org/bot{TOKEN}/getUpdates",
        params={
            "offset": int(state.get("telegram_update_offset", 0)),
            "timeout": 0,
            "allowed_updates": '["callback_query"]',
        },
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError("텔레그램 승인 확인 실패: " + payload.get("description", "unknown"))
    updates = payload.get("result", [])
    # Stage callback mutations on an isolated copy. If durable persistence
    # fails, the live in-memory state must remain unapproved so the scanner
    # cannot open a PAPER position later in this same process.
    staged_state = copy.deepcopy(state)
    processed = process_telegram_updates(staged_state, updates, CHAT_ID, now_utc())
    if updates:
        save_state(staged_state)
        state.clear()
        state.update(staged_state)
    for acknowledgement in processed["acknowledgements"]:
        ack = SESSION.post(
            f"https://api.telegram.org/bot{TOKEN}/answerCallbackQuery",
            json=acknowledgement,
            timeout=20,
        )
        ack.raise_for_status()
    print(f"APPROVAL_UPDATES: {len(updates)} received")


def send_paper_approval_request(state, item, budget):
    """Persist an expiring approval before sending its Telegram buttons."""
    if not TOKEN or not CHAT_ID:
        print(f"APPROVAL_BLOCKED {item['market']}: Telegram secrets unavailable")
        return False
    market = item["market"]
    pending = state.setdefault("pending_approvals", {})
    entry = pending.get(market)
    if isinstance(entry, dict) and entry.get("status") == "rejected":
        try:
            rejected_until = datetime.fromisoformat(entry["expires_at"].replace("Z", "+00:00"))
            if rejected_until.tzinfo is not None and now_utc() < rejected_until:
                print(f"APPROVAL_REJECTED_COOLDOWN {market}: 재요청 대기")
                return False
        except (KeyError, TypeError, ValueError):
            print(f"APPROVAL_REJECTED_COOLDOWN {market}: 만료정보 오류로 재요청 차단")
            return False
    if not isinstance(entry, dict) or entry.get("status") != "pending":
        candidate = dict(item)
        candidate["budget"] = int(budget)
        request = create_pending_approval(
            state, market, candidate, now_utc(), ttl_seconds=600
        )
        if request is None:
            return False
        entry = request["entry"]
        save_state(state)
        reply_markup = request["reply_markup"]
    elif entry.get("notification_sent"):
        return False
    else:
        reply_markup = {
            "inline_keyboard": [[
                {"text": "가상매수 승인", "callback_data": f"paper:approve:{market}:{entry['nonce']}"},
                {"text": "거절", "callback_data": f"paper:reject:{market}:{entry['nonce']}"},
            ]]
        }

    candidate = entry.get("candidate", {})
    message = (
        "🛡️ 업비트 가상매매 승인 요청\n"
        f"종목: {market}\n"
        f"기준가: {float(candidate.get('price', item['price'])):,.8g}원\n"
        f"가상 예산: {int(candidate.get('budget', budget)):,}원\n"
        f"진입 점수: {int(candidate.get('entry_score', item['entry_score']))}/100 · "
        f"패턴: {int(candidate.get('pattern', item['pattern']))}/100\n"
        f"손절: {fmt(float(candidate.get('stop', item.get('stop', 0))))}원 · "
        f"목표: {fmt(float(candidate.get('target1', item.get('target1', 0))))}/"
        f"{fmt(float(candidate.get('target2', item.get('target2', 0))))}원\n"
        "유효시간 10분. 승인 후 다음 스캔에서 모든 조건을 재검증합니다."
    )
    response = SESSION.post(
        f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        json={"chat_id": CHAT_ID, "text": message, "reply_markup": reply_markup},
        timeout=20,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError("텔레그램 승인 요청 전송 실패: " + result.get("description", "unknown"))
    entry["notification_sent"] = True
    entry["message_id"] = result.get("result", {}).get("message_id")
    save_state(state)
    print(f"APPROVAL_REQUEST_SENT {market}")
    return True


def flush_pending_notifications(state):
    """Send the durable outbox in order; failed messages remain for the next run."""
    pending = state.setdefault("pending_notifications", [])
    while pending:
        item = pending[0]
        if not isinstance(item, dict) or not isinstance(item.get("message"), str):
            raise RuntimeError("알림 대기열 형식 오류: 기록을 보호하기 위해 전송 중단")
        # Delivery is at-least-once: a network timeout after Telegram accepts a
        # message can cause that message to be sent again on the next run.
        send(item["message"])
        pending.pop(0)
        save_state(state)
    print("OUTBOX_FLUSHED: 대기 중인 텔레그램 알림 전송 완료")


def empty_state():
    return {
        "cash": STARTING_CASH,
        "positions": {},
        "closed_trades": [],
        "cooldowns": {},
        "pending_notifications": [],
        "pending_approvals": {},
        "telegram_update_offset": 0,
        "realized_pnl": 0.0,
        "daily_pnl_date": datetime.now(KST).date().isoformat(),
        "daily_realized_pnl": 0.0,
        "daily_start_equity": STARTING_CASH,
        "starting_equity": STARTING_CASH,
        "peak_equity": STARTING_CASH,
        "max_drawdown_pct": 0.0,
        "equity_snapshots": [{
            "timestamp": now_utc().isoformat(),
            "equity": STARTING_CASH,
            "unrealized_pnl": 0.0,
        }],
        "shadow_accounts": create_shadow_accounts(STARTING_CASH),
    }


def add_daily_realized_pnl(state, pnl):
    """Maintain today's realized P&L independently of the rolling exit history."""
    today = datetime.now(KST).date().isoformat()
    if state.get("daily_pnl_date") != today:
        state["daily_pnl_date"] = today
        state["daily_realized_pnl"] = 0.0
    state["daily_realized_pnl"] = round(
        float(state.get("daily_realized_pnl", 0.0)) + float(pnl), 2
    )


def _validate_persisted_number(state, key, *, minimum=None):
    """Reject booleans and non-finite values in account ledgers."""
    value = state.get(key)
    if isinstance(value, bool):
        raise ValueError(f"{key} 숫자 형식 오류")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{key} 숫자 형식 오류")
    if not math.isfinite(number) or (minimum is not None and number < minimum):
        raise ValueError(f"{key} 숫자 범위 오류")
    return number


def _validate_nested_persisted_number(value, label, *, minimum=None):
    """Validate a nested persisted financial value without accepting bools."""
    if isinstance(value, bool):
        raise ValueError(f"{label} 숫자 형식 오류")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{label} 숫자 형식 오류")
    if not math.isfinite(number) or (minimum is not None and number < minimum):
        raise ValueError(f"{label} 숫자 범위 오류")
    return number


def load_state():
    if not os.path.exists(STATE_FILE):
        print("STATE: 새 가상계좌 생성")
        return empty_state()

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            raise ValueError("계좌 상태 최상위 형식 오류")
        # Migrate older accounts while preserving today's realized P&L.
        has_daily_ledger = (
            "daily_pnl_date" in state and "daily_realized_pnl" in state
        )
        # Capture migration presence before defaults populate missing keys.
        has_peak_equity = "peak_equity" in state
        has_max_drawdown = "max_drawdown_pct" in state
        defaults = empty_state()
        for key, value in defaults.items():
            state.setdefault(key, value)
        _validate_persisted_number(state, "cash", minimum=0)
        _validate_persisted_number(state, "realized_pnl")
        if not isinstance(state.get("closed_trades"), list):
            raise ValueError("closed_trades 형식 오류")
        for index, trade in enumerate(state["closed_trades"]):
            if not isinstance(trade, dict):
                raise ValueError(f"closed_trades[{index}] 형식 오류")
            if "pnl" not in trade:
                raise ValueError(f"closed_trades[{index}].pnl 누락")
            pnl_value = trade["pnl"]
            if isinstance(pnl_value, bool):
                raise ValueError(f"closed_trades[{index}].pnl 숫자 형식 오류")
            try:
                pnl_number = float(pnl_value)
            except (TypeError, ValueError, OverflowError):
                raise ValueError(f"closed_trades[{index}].pnl 숫자 형식 오류")
            if not math.isfinite(pnl_number):
                raise ValueError(f"closed_trades[{index}].pnl 숫자 범위 오류")
        if not isinstance(state.get("pending_approvals"), dict):
            raise ValueError("pending_approvals 형식 오류")
        if not has_daily_ledger:
            today = datetime.now(KST).date()
            migrated_daily_pnl = 0.0
            for trade in state.get("closed_trades", []):
                try:
                    closed_at = datetime.fromisoformat(
                        trade["closed_at"]
                    ).astimezone(KST)
                    if closed_at.date() == today:
                        migrated_daily_pnl += float(trade.get("pnl", 0))
                except (KeyError, TypeError, ValueError):
                    continue
            state["daily_pnl_date"] = today.isoformat()
            state["daily_realized_pnl"] = round(migrated_daily_pnl, 2)
        _validate_persisted_number(state, "daily_realized_pnl")
        for key, minimum in (
            ("daily_start_equity", 0),
            ("starting_equity", 0),
            ("peak_equity", 0),
            ("max_drawdown_pct", 0),
        ):
            _validate_persisted_number(state, key, minimum=minimum)
        if not isinstance(state["positions"], dict):
            raise ValueError("positions 형식 오류")
        for market, position in state["positions"].items():
            if not isinstance(position, dict):
                raise ValueError(f"positions[{market}] 형식 오류")
            for key in ("entry", "quantity", "cost_remaining", "stop", "target1", "target2"):
                if key in position:
                    _validate_nested_persisted_number(
                        position[key], f"positions[{market}].{key}", minimum=0
                    )
        if not isinstance(state.get("cooldowns"), dict):
            raise ValueError("cooldowns 형식 오류")
        if not isinstance(state.get("equity_snapshots"), list):
            raise ValueError("equity_snapshots 형식 오류")
        if not state["equity_snapshots"]:
            # Older accounts may have no drawdown history. Seed a transparent
            # book-value baseline; future snapshots then measure drawdown from
            # the migration point without pretending to reconstruct past marks.
            book_value = float(state.get("cash", 0.0)) + sum(
                float(position.get("cost_remaining", 0.0))
                for position in state["positions"].values()
            )
            state["equity_snapshots"].append({
                "timestamp": "migration-baseline",
                "equity": round(book_value, 2),
                "unrealized_pnl": 0.0,
            })
        snapshot_values = []
        for index, row in enumerate(state["equity_snapshots"]):
            if not isinstance(row, dict):
                raise ValueError(f"equity_snapshots[{index}] 형식 오류")
            if "equity" in row:
                snapshot_values.append(_validate_nested_persisted_number(
                    row["equity"], f"equity_snapshots[{index}].equity", minimum=0
                ))
            if "unrealized_pnl" in row:
                _validate_nested_persisted_number(
                    row["unrealized_pnl"],
                    f"equity_snapshots[{index}].unrealized_pnl",
                )
        observed_peak = max(snapshot_values, default=float(state.get("cash", 0.0)))
        if not has_peak_equity:
            state["peak_equity"] = observed_peak
        if not has_max_drawdown:
            running_peak = 0.0
            observed_mdd = 0.0
            for value in snapshot_values:
                running_peak = max(running_peak, value)
                if running_peak > 0:
                    observed_mdd = max(observed_mdd, (running_peak - value) / running_peak * 100)
            state["max_drawdown_pct"] = round(observed_mdd, 6)
        if not isinstance(state["pending_notifications"], list):
            raise ValueError("pending_notifications 형식 오류")
        print(
            f"STATE: 기존 기록 불러오기 성공 / 현금 {state['cash']:,.0f}원"
            f" / 보유 {len(state['positions'])}종목"
        )
        return state
    except (json.JSONDecodeError, OSError, ValueError, TypeError) as exc:
        # Never overwrite a damaged trading history with a fresh account.
        raise RuntimeError(f"{STATE_FILE} 읽기 실패. 기존 기록 보호를 위해 실행 중단: {exc}")


def save_state(state):
    temp = STATE_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(temp, STATE_FILE)
    print("STATE_SAVED: 가상매매 기록 저장 완료")


def score_candidate(volume_ratio, close_position, change_pct, turnover, bullish):
    """Compatibility wrapper around the shared live/replay scoring implementation."""
    return shared_score_candidate(
        volume_ratio, close_position, change_pct, turnover, bullish
    )

def record_close(state, market, position, price, reason):
    quantity = position["quantity"]
    fill = PAPER_BROKER.sell(market, price, quantity)
    proceeds = fill["received"]
    cost = position["cost_remaining"]
    pnl = proceeds - cost
    state["cash"] += proceeds
    state["realized_pnl"] += pnl
    add_daily_realized_pnl(state, pnl)
    state["closed_trades"].append({
        "market": market,
        "entry": position["entry"],
        "exit": price,
        "pnl": round(pnl, 2),
        "reason": reason,
        "strategy": position.get("strategy", "기존 기록/미분류"),
        "trade_id": position.get("trade_id"),
        "opened_at": position.get("opened_at"),
        "closed_at": now_utc().isoformat(),
        "risk_multiplier": position.get("risk_multiplier"),
        "risk_profile": position.get("risk_profile"),
    })
    state["closed_trades"] = state["closed_trades"][-200:]
    state["cooldowns"][market] = now_utc().isoformat()


def manage_positions(state, ticker_by_market):
    alerts = []
    for market in list(state["positions"]):
        position = state["positions"][market]
        ticker = ticker_by_market.get(market)
        if not ticker:
            continue

        raw_price = ticker.get("trade_price")
        # A malformed quote must never be interpreted as a stop or target fill.
        # In particular, +inf compares above take-profit levels and could falsely
        # close a position; -inf/zero could falsely trigger a stop.
        if isinstance(raw_price, bool):
            print(f"EXIT_PRICE_INVALID {market}: boolean quote")
            continue
        try:
            price = float(raw_price)
        except (TypeError, ValueError, OverflowError):
            print(f"EXIT_PRICE_INVALID {market}: non-numeric quote")
            continue
        if not math.isfinite(price) or price <= 0:
            print(f"EXIT_PRICE_INVALID {market}: non-finite or non-positive quote")
            continue

        entry = position["entry"]

        if price <= position["stop"]:
            record_close(state, market, position, price, "손절")
            del state["positions"][market]
            alerts.append(
                f"🔴 가상 손절 {market}\n"
                f"진입 {fmt(entry)}원 → 청산 {fmt(price)}원"
            )
            continue

        if not position["target1_done"] and price >= position["target1"]:
            sell_qty = position["quantity"] * 0.5
            fill = PAPER_BROKER.sell(market, price, sell_qty)
            proceeds = fill["received"]
            cost = position["cost_remaining"] * 0.5
            state["cash"] += proceeds
            partial_pnl = proceeds - cost
            state["realized_pnl"] += partial_pnl
            add_daily_realized_pnl(state, partial_pnl)
            state["closed_trades"].append({
                "market": market,
                "entry": entry,
                "exit": price,
                "pnl": round(partial_pnl, 2),
                "reason": "1차 목표 부분매도",
                "strategy": position.get("strategy", "기존 기록/미분류"),
                "trade_id": position.get("trade_id"),
                "opened_at": position.get("opened_at"),
                "closed_at": now_utc().isoformat(),
                "risk_multiplier": position.get("risk_multiplier"),
                "risk_profile": position.get("risk_profile"),
            })
            state["closed_trades"] = state["closed_trades"][-200:]
            position["quantity"] -= sell_qty
            position["cost_remaining"] -= cost
            position["target1_done"] = True
            alerts.append(
                f"🟡 1차 목표 도달 {market}\n"
                f"절반 가상매도 · 매도가 {fmt(price)}원"
            )

        if market in state["positions"] and price >= position["target2"]:
            record_close(state, market, position, price, "2차 목표")
            del state["positions"][market]
            alerts.append(
                f"🟢 2차 목표 도달 {market}\n"
                f"잔여 물량 가상청산 · {fmt(price)}원"
            )

    return alerts


def scan_market(coin):
    market = coin["market"]
    candles = api("/candles/minutes/5", {"market": market, "count": 22})
    audit = build_scan_audit_record(coin, candles)
    try:
        append_scan_audit(audit)
    except OSError as exc:
        # Audit I/O must never silently corrupt paper state; surface the loss
        # while preserving the established scanner behavior.
        print(f"SCAN_AUDIT_WRITE_ERROR {market}: {type(exc).__name__}: {exc}")
    if not audit["eligible"]:
        return None

    volume_ratio = audit["features"]["volume_ratio"]
    change_pct = audit["features"]["ticker_change_24h_pct"]
    pattern = audit["scores"]["pattern"]
    entry_score = audit["scores"]["entry_score"]
    category = audit["category"]
    price = float(coin["trade_price"])
    return {
        "market": market,
        "price": price,
        "stop": price * 0.98,
        "target1": price * 1.03,
        "target2": price * 1.06,
        "ratio": volume_ratio,
        "change": change_pct,
        "pattern": pattern,
        "entry_score": entry_score,
        "category": category,
    }


def _today_realized_from_history(state, today):
    migrated = 0.0
    for trade in state.get("closed_trades", []):
        try:
            closed_at = datetime.fromisoformat(trade["closed_at"]).astimezone(KST)
            if closed_at.date().isoformat() == today:
                migrated += float(trade.get("pnl", 0))
        except (KeyError, TypeError, ValueError):
            continue
    return round(migrated, 2)


def ensure_daily_equity_baseline(state, ticker_by_market):
    """Set a KST day-start equity baseline before managing or opening positions.

    On migration, prior intraday unrealized movement cannot be reconstructed;
    seed from current equity minus today's already-recorded realized P&L.
    From the next scan onward, open-position mark-to-market changes count.
    """
    today = datetime.now(KST).date().isoformat()
    new_day = state.get("daily_pnl_date") != today
    if new_day:
        state["daily_pnl_date"] = today
        state["daily_realized_pnl"] = _today_realized_from_history(state, today)

    if new_day or "daily_start_equity" not in state:
        mark = mark_to_market(state, ticker_by_market, PAPER_BROKER)
        state["daily_start_equity"] = round(
            mark["equity"] - float(state.get("daily_realized_pnl", 0.0)), 2
        )
    return float(state["daily_start_equity"])


def daily_pnl_including_open_positions(state, ticker_by_market=None):
    """Return today's realized plus unrealized P&L from the KST day-start baseline.

    The baseline prevents a carried position's pre-existing lifetime loss from
    being counted again, while today's mark-to-market movement remains subject
    to the daily loss guard. Legacy callers without a baseline retain the
    realized-ledger fallback.
    """
    today = datetime.now(KST).date().isoformat()
    if state.get("daily_pnl_date") != today:
        state["daily_pnl_date"] = today
        state["daily_realized_pnl"] = _today_realized_from_history(state, today)

    if "daily_start_equity" in state and ticker_by_market is not None:
        mark = mark_to_market(state, ticker_by_market, PAPER_BROKER)
        # An unpriced holding makes today's portfolio loss unknowable. Block
        # new entries via the risk gate's non-finite-input fail-closed path.
        if mark.get("unpriced_markets"):
            print(
                "RISK_DATA_UNAVAILABLE: 미평가 보유 종목 "
                + ", ".join(mark["unpriced_markets"])
                + " — 신규 진입 차단"
            )
            return float("-inf")
        return round(mark["equity"] - float(state["daily_start_equity"]), 2)
    return float(state.get("daily_realized_pnl", 0.0))


def commit_paper_entry(state, market, position, budget, now=None):
    """Atomically persist approval consumption, cash debit, and PAPER position.

    PaperBroker.buy is a local calculation with no external side effect, so the
    fill can be prepared first. One durable state replacement then records the
    consumed approval and matching position together. If persistence fails,
    the caller's state remains untouched and no position is considered opened.
    """
    approval = state.get("pending_approvals", {}).get(market)
    positions = state.get("positions", {})
    if not isinstance(approval, dict) or approval.get("status") != "approved":
        return False
    # Re-check the portfolio-wide slot limit at the durable commit boundary.
    # This closes the gap between an earlier risk check and a concurrent/stale entry.
    if not isinstance(positions, dict) or market in positions or len(positions) >= MAX_POSITIONS:
        return False
    if not isinstance(market, str) or re.fullmatch(r"KRW-[A-Z0-9]+", market) is None:
        return False
    if not isinstance(position, dict):
        return False
    trade_id = position.get("trade_id")
    if not isinstance(trade_id, str) or not trade_id:
        return False
    # Validate the full financial position before it reaches the durable ledger.
    # load_state performs the same checks after restart; enforce them at entry too.
    for key in ("entry", "quantity", "cost_remaining", "stop", "target1", "target2"):
        value = position.get(key)
        if isinstance(value, bool):
            return False
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(number) or number <= 0:
            return False
    # bool is an int subclass; never allow True/False to masquerade as cash.
    if isinstance(budget, bool) or isinstance(state.get("cash"), bool):
        return False
    try:
        budget_value = float(budget)
        cash_value = float(state.get("cash"))
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isfinite(budget_value) or budget_value <= 0:
        return False
    if not math.isfinite(cash_value) or cash_value < budget_value:
        return False

    staged_state = copy.deepcopy(state)
    staged_approval = staged_state["pending_approvals"][market]
    staged_approval["status"] = "consumed"
    staged_approval["consumed_at"] = (now or now_utc()).isoformat()
    staged_state["cash"] = round(cash_value - budget_value, 2)
    staged_state["positions"][market] = copy.deepcopy(position)
    save_state(staged_state)
    state.clear()
    state.update(staged_state)
    return True


def open_paper_positions(state, groups, ticker_by_market=None, market_context_by_market=None, dynamic_risk_profile=None):
    opened = []
    candidates = groups["강한 매집 후보"] + groups["초기 매집 의심 후보"]
    candidates.sort(key=lambda x: (x["entry_score"], x["pattern"]), reverse=True)
    now = now_utc()
    state.setdefault("pending_approvals", {})
    expired = expire_pending_approvals(state, now)
    if expired:
        print("APPROVALS_EXPIRED:", ", ".join(expired))

    # Evaluate every candidate first, using measured market trend and spread.
    market_context_by_market = market_context_by_market or {}
    dynamic_risk_profile = dynamic_risk_profile or {"level": "자료부족", "multiplier": 0.70, "reason": "위험 프로필 미전달"}
    history_metrics = calculate_metrics(state)
    for item in candidates:
        item["reentry_warning"] = post_stop_reentry_warning(history_metrics, item["market"])
        if item["reentry_warning"]:
            print("REENTRY_CAUTION:", item["reentry_warning"])

        item["market_context"] = market_context_by_market.get(
            item["market"], {"market_change_pct": -99.0, "spread_pct": 99.0}
        )
        item["opinion"] = advise(item, item["market_context"])

    for item in candidates:
        if len(opened) >= MAX_NEW_TRADES_PER_SCAN:
            break
        if len(state["positions"]) >= MAX_POSITIONS:
            break

        market = item["market"]
        if market in state["positions"]:
            continue

        # The local advisor's BUY/WAIT/REJECT decision is mandatory here.
        if item["opinion"].action != "BUY":
            continue

        daily_pnl = daily_pnl_including_open_positions(state, ticker_by_market)

        gate = approve_entry(
            item, state["cash"], state["positions"], daily_pnl, limits=RISK_LIMITS,
            consecutive_losses=count_consecutive_losing_lifecycles(
                state.get("closed_trades", []), state.get("positions", {})
            )
        )
        if not gate["approved"]:
            print(f"RISK_REJECT {market}: {', '.join(gate['reasons'])}")
            continue

        last_exit = state["cooldowns"].get(market)
        if market_cooldown_active(last_exit, now, COOLDOWN_HOURS):
            print(f"COOLDOWN_REJECT {market}: 최근 청산 기록이 유효한 대기시간을 충족하지 않았거나 시간이 올바르지 않음")
            continue

        base_budget = min(POSITION_BUDGET, gate["budget"])
        multiplier = min(1.0, max(0.0, float(dynamic_risk_profile.get("multiplier", 0.70))))
        budget = int((base_budget * multiplier) // 1000) * 1000
        if budget < 5000:
            break

        # No new virtual position without an explicit Telegram callback.
        # Advisor BUY and risk checks above are repeated on this fresh scan.
        if not TOKEN or not CHAT_ID:
            print(f"APPROVAL_BLOCKED {market}: Telegram secrets unavailable")
            continue
        approval = state.setdefault("pending_approvals", {}).get(market)
        if not isinstance(approval, dict) or approval.get("status") != "approved":
            send_paper_approval_request(state, item, budget)
            continue
        try:
            expires_at = datetime.fromisoformat(approval["expires_at"].replace("Z", "+00:00"))
            requested_price = float(approval["candidate"]["price"])
            approved_budget = int(approval["candidate"].get("budget", 0))
            approved_score = int(approval["candidate"].get("entry_score", 0))
        except (KeyError, TypeError, ValueError):
            approval["status"] = "stale"
            print(f"APPROVAL_INVALID {market}: malformed approval state")
            continue
        price_drift_pct = abs(float(item["price"]) / requested_price - 1) * 100 if requested_price > 0 else 999
        if expires_at.tzinfo is None or now >= expires_at or price_drift_pct > 1.5:
            approval["status"] = "stale"
            print(f"APPROVAL_STALE {market}: expiry or price drift {price_drift_pct:.2f}%")
            continue
        if budget > approved_budget:
            approval["status"] = "stale"
            print(f"APPROVAL_BUDGET_REJECT {market}: current budget exceeds approved budget")
            continue
        if int(item["entry_score"]) < max(80, approved_score - 5):
            approval["status"] = "stale"
            print(f"APPROVAL_SCORE_REJECT {market}: current entry score fell materially")
            continue

        entry = item["price"]
        # The broker fill is a local calculation, not an external side effect.
        # Persist its position, cash debit, and one-time approval consumption
        # together so a restart cannot leave a consumed approval without a fill.
        fill = PAPER_BROKER.buy(market, entry, budget)
        effective_entry = fill["fill_price"]
        position = {
            "entry": effective_entry,
            "requested_entry": entry,
            "quantity": fill["quantity"],
            "cost_remaining": budget,
            "entry_fee": fill["fee"],
            # Risk and profit levels are anchored to the simulated fill,
            # not the pre-slippage quote.
            "stop": effective_entry * 0.98,
            "target1": effective_entry * 1.03,
            "target2": effective_entry * 1.06,
            "target1_done": False,
            "opened_at": now.isoformat(),
            "trade_id": f"{market}|{now.isoformat()}",
            "pattern": item["pattern"],
            "entry_score": item["entry_score"],
            "strategy": item.get("category", "기존 기록/미분류"),
            "risk_profile": dynamic_risk_profile.get("level", "자료부족"),
            "risk_multiplier": multiplier,
            "base_budget": base_budget,
            "initial_budget": budget,
        }
        if not commit_paper_entry(state, market, position, budget, now):
            print(f"APPROVAL_COMMIT_REJECT {market}: approval or account state changed")
            continue
        opened.append((market, position))

    return opened


def build_message(groups, opened, trade_alerts, state, ticker_by_market, market_regime=None, dynamic_risk_profile=None):
    now_text = datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")
    lines = [
        "🔎 업비트 3단계 매집 검색 · 가상매매",
        now_text,
        f"검색 제외: 스테이블코인 {len(EXCLUDED_MARKETS)}종",
        "",
    ]
    regime = market_regime or {"level": "데이터부족", "reason": "시장 위험도 자료 없음"}
    mtf = regime.get("multi_timeframe", {})
    mtf_intervals = mtf.get("intervals", {})
    lines.extend([
        f"【비트코인 다중 시간대: {mtf.get('bias', '데이터 부족')} · {mtf.get('alignment', '판단 보류')}】",
        *[
            f"{label}: {data.get('trend', '데이터부족')} "
            + (f"({data['change_pct']:+.2f}%)" if data.get("change_pct") is not None else "(자료 없음)")
            for label, data in (("5분봉·약 1시간", mtf_intervals.get("5m", {})),
                                ("1시간봉·약 6시간", mtf_intervals.get("1h", {})),
                                ("4시간봉·약 24시간", mtf_intervals.get("4h", {})))
        ],
        "※ 완성된 캔들 기준: 약 1시간·6시간·24시간 추세를 신규 진입 차단 및 예산 조정에 반영합니다.",
        "",
    ])
    risk_profile = dynamic_risk_profile or {"level": "자료부족", "multiplier": 0.70, "reason": "프로필 자료 없음"}
    btc_text = "확인 불가" if regime.get("btc_change_pct") is None else f"{regime['btc_change_pct']:+.2f}%"
    lines.extend([
        f"【시장 전체 위험도: {regime.get('level', '데이터부족')}】",
        f"상위 거래대금 평균: {regime.get('average_change_pct', 0):+.2f}% · 하락 종목 비중: {regime.get('negative_ratio_pct', 0):.1f}%",
        f"비트코인 24시간 등락: {btc_text}",
        f"판단: {regime.get('reason', '자료 부족')}",
        "※ 고위험·비트코인 다중 시간대 하락·시장 데이터 부족 시 신규 진입은 WAIT로 차단합니다. 주의·혼조 구간은 예산을 축소합니다.",
        f"【동적 가상매수 예산: {risk_profile['level']} · {risk_profile['multiplier'] * 100:.0f}%】",
        f"적용 근거: {risk_profile['reason']}",
        "※ 기존 1종목 한도 20만원을 넘지 않으며, 위험도에 따라 가상 진입 예산만 축소합니다.",
        "",
    ])

    for category in ("강한 매집 후보", "초기 매집 의심 후보", "거래량 급증 후보"):
        lines.append(f"【{category}】")
        coins = groups[category]
        if not coins:
            lines.extend(["현재 후보 없음", ""])
            continue

        for item in coins[:3]:
            lines.extend([
                f"🟢 {item['market']}",
                f"매집 패턴 점수: {item['pattern']}/100",
                f"진입 조건 점수: {item['entry_score']}/100",
                f"현재가: {fmt(item['price'])}원",
                f"손절 기준: {fmt(item['stop'])}원",
                f"1차/2차 목표: {fmt(item['target1'])}/{fmt(item['target2'])}원",
                f"거래량: 평균 대비 {item['ratio']:.1f}배",
                f"24시간 등락률: {item['change']:.2f}%",
                f"시장 평균 변화: {item.get('market_context', {}).get('market_change_pct', 0):.2f}%",
                f"호가 스프레드: {item.get('market_context', {}).get('spread_pct', 99):.3f}%",
                format_opinion(item["opinion"]) if item.get("opinion") else "무료 로컬 분석 의견: WAIT (아직 평가 전)",
                item.get("reentry_warning") or "",
                "",
            ])

    if opened:
        lines.extend(["【신규 가상매수】"])
        for market, position in opened:
            lines.append(
                f"{market} · 진입 {fmt(position['entry'])}원 · "
                f"손절 {fmt(position['stop'])}원 · "
                f"목표 {fmt(position['target1'])}/{fmt(position['target2'])}원"
            )
        lines.append("")

    if trade_alerts:
        lines.extend(["【가상매매 청산 알림】", *trade_alerts, ""])

    mark = mark_to_market(state, ticker_by_market, PAPER_BROKER)
    metrics = calculate_metrics(state, mark["equity"])

    lines.extend([
        "【가상계좌 현황】",
        f"가상 현금: {fmt(state['cash'])}원",
        f"보유 종목: {len(state['positions'])}/{MAX_POSITIONS}",
        f"실현 손익: {state['realized_pnl']:+,.0f}원",
        f"미실현 손익: {mark['unrealized_pnl']:+,.0f}원",
        f"총 평가금액: {mark['equity']:,.0f}원",
        "",
        format_metrics(metrics),
        "",
        "※ 규칙 기반 모의매매이며 실제 매수·매도 주문은 하지 않습니다.",
        "※ 가정 비용 반영: 매수·매도 수수료 0.05%, 체결 슬리피지 0.10% (실제 거래소 조건과 다를 수 있음).",
    ])
    lines.extend(["", *format_shadow_comparison(state, ticker_by_market, PAPER_BROKER)])
    return "\n".join(lines)


def fetch_btc_multi_timeframe_trend():
    """Fetch BTC candles for roughly 1h, 6h and 24h trend horizons."""
    candles_by_interval = {}
    requests_by_interval = {"5m": ("/candles/minutes/5", 14),
                            "1h": ("/candles/minutes/60", 8),
                            "4h": ("/candles/minutes/240", 8)}
    for interval, (path, count) in requests_by_interval.items():
        try:
            candles_by_interval[interval] = api(path, {"market": "KRW-BTC", "count": count})
        except Exception as exc:
            candles_by_interval[interval] = []
            print(f"BTC_TREND_UNAVAILABLE {interval}: {type(exc).__name__}: {exc}")
    return analyze_multi_timeframe_trend(candles_by_interval)

def calculate_market_change(tickers, limit=10):
    """Average 24h change of the most liquid KRW markets as a breadth proxy."""
    liquid = [
        item for item in tickers
        if item.get("market", "").startswith("KRW-")
        and item.get("market") not in EXCLUDED_MARKETS
    ]
    liquid.sort(key=lambda item: item.get("acc_trade_price_24h", 0), reverse=True)
    sample = liquid[:limit]
    if not sample:
        raise ValueError("시장 흐름 계산에 필요한 티커 데이터가 없습니다.")
    return sum(float(item["signed_change_rate"]) * 100 for item in sample) / len(sample)


def calculate_spread_pct(orderbook):
    """Calculate best ask/bid spread in percent; reject malformed books."""
    units = orderbook.get("orderbook_units") or []
    if not units:
        raise ValueError("호가 데이터가 비어 있습니다.")
    bid = float(units[0]["bid_price"])
    ask = float(units[0]["ask_price"])
    midpoint = (ask + bid) / 2
    if bid <= 0 or ask <= 0 or ask < bid or midpoint <= 0:
        raise ValueError("호가 데이터가 유효하지 않습니다.")
    return (ask - bid) / midpoint * 100


def fetch_market_context(groups, tickers, market_regime=None):
    candidates = (
        groups["강한 매집 후보"] + groups["초기 매집 의심 후보"]
        + groups["거래량 급증 후보"]
    )
    contexts = {}
    market_regime = market_regime or classify_market_regime(tickers)
    markets = list(dict.fromkeys(item["market"] for item in candidates))
    if not markets:
        return contexts

    # Missing or malformed ticker breadth must fail closed, not crash the scan.
    try:
        market_change = calculate_market_change(tickers)
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
        market_change = -99.0
        print(f"MARKET_CONTEXT_UNAVAILABLE: {type(exc).__name__}: {exc}")
    try:
        books = api("/orderbook", {"markets": ",".join(markets)})
        book_by_market = {book["market"]: book for book in books}
    except Exception as exc:
        print(f"ORDERBOOK_CONTEXT_ERROR: {type(exc).__name__}: {exc}")
        book_by_market = {}

    for item in candidates:
        market = item["market"]
        try:
            spread = calculate_spread_pct(book_by_market[market])
            contexts[market] = {"market_change_pct": market_change, "spread_pct": spread, "market_regime": market_regime.get("level", "데이터부족"), "multi_timeframe": market_regime.get("multi_timeframe", {})}
        except (KeyError, TypeError, ValueError) as exc:
            contexts[market] = {"market_change_pct": market_change, "spread_pct": 99.0, "market_regime": market_regime.get("level", "데이터부족"), "multi_timeframe": market_regime.get("multi_timeframe", {})}
            print(f"SPREAD_UNAVAILABLE {market}: {exc}")
    return contexts


def main():
    started = time.monotonic()
    print("SCAN_START:", datetime.now(KST).isoformat())
    state = load_state()
    try:
        poll_telegram_approval_callbacks(state)
    except Exception as exc:
        # Polling failures never create implicit approvals; pending entries stay blocked.
        print(f"APPROVAL_POLL_ERROR: {type(exc).__name__}: {exc}")

    markets = api("/market/all", {"isDetails": "false"})
    krw_markets = [m["market"] for m in markets if m["market"].startswith("KRW-")]
    tickers = []
    for offset in range(0, len(krw_markets), 100):
        tickers.extend(api("/ticker", {"markets": ",".join(krw_markets[offset:offset + 100])}))

    ticker_by_market = {item["market"]: item for item in tickers}
    market_regime = classify_market_regime(tickers)
    market_regime["multi_timeframe"] = fetch_btc_multi_timeframe_trend()
    dynamic_risk_profile = calculate_dynamic_risk_profile(market_regime, market_regime["multi_timeframe"])
    print(f"DYNAMIC_RISK: {dynamic_risk_profile}")
    print(
        f"BTC_MTF: {market_regime['multi_timeframe']['bias']} "
        f"alignment={market_regime['multi_timeframe']['alignment']} "
        f"details={market_regime['multi_timeframe']['intervals']}"
    )
    print(
        f"MARKET_REGIME: {market_regime['level']} "
        f"avg={market_regime['average_change_pct']:+.2f}% "
        f"negative={market_regime['negative_ratio_pct']:.1f}% "
        f"reason={market_regime['reason']}"
    )
    ensure_daily_equity_baseline(state, ticker_by_market)
    seeded_shadow = seed_shadow_accounts_from_primary(state, MAX_POSITIONS)
    if seeded_shadow:
        print(f"SHADOW_BASELINE_SEEDED: {seeded_shadow}")
    shadow_alerts = manage_shadow_accounts(state, ticker_by_market, PAPER_BROKER)
    if shadow_alerts:
        print(f"SHADOW_EXIT_EVENTS: {shadow_alerts}")
    trade_alerts = manage_positions(state, ticker_by_market)

    ranked = sorted(tickers, key=lambda x: x["acc_trade_price_24h"], reverse=True)
    groups = {
        "강한 매집 후보": [],
        "초기 매집 의심 후보": [],
        "거래량 급증 후보": [],
    }

    checked = 0
    errors = 0
    for coin in ranked:
        if not is_candidate_market(coin["market"]):
            continue
        if checked >= SCAN_LIMIT:
            break
        if coin["acc_trade_price_24h"] < MIN_TURNOVER:
            continue
        if not -5 <= coin["signed_change_rate"] * 100 <= 10:
            continue

        checked += 1
        try:
            result = scan_market(coin)
            if result:
                groups[result["category"]].append(result)
        except Exception as exc:
            errors += 1
            print(f"COIN_SCAN_ERROR {coin['market']}: {type(exc).__name__}: {exc}")
        time.sleep(0.15)

    for items in groups.values():
        items.sort(key=lambda x: (x["pattern"], x["entry_score"]), reverse=True)

    market_context_by_market = fetch_market_context(groups, tickers, market_regime)
    for context in market_context_by_market.values():
        context["multi_timeframe"] = market_regime["multi_timeframe"]
    opened = open_paper_positions(state, groups, ticker_by_market, market_context_by_market, dynamic_risk_profile)
    mirrored_entries = mirror_shadow_entries(state, opened, PAPER_BROKER, MAX_POSITIONS)
    if mirrored_entries:
        print(f"SHADOW_ENTRIES: {mirrored_entries}")
    for item in groups["거래량 급증 후보"]:
        item["market_context"] = market_context_by_market.get(
            item["market"], {"market_change_pct": -99.0, "spread_pct": 99.0}
        )
        item["opinion"] = advise(item, item["market_context"])
    mark = mark_to_market(state, ticker_by_market, PAPER_BROKER)
    record_equity_snapshot(state, mark, datetime.now(KST).isoformat())
    record_shadow_snapshots(state, ticker_by_market, PAPER_BROKER)
    # Persist trading state before attempting Telegram delivery.
    save_state(state)

    message = build_message(groups, opened, trade_alerts, state, ticker_by_market, market_regime, dynamic_risk_profile)
    # Weekly/monthly reports are added to the durable outbox only when a
    # completed reporting period changes; period markers prevent repeats.
    periodic_reports = collect_periodic_reports(state, datetime.now(KST))
    if periodic_reports:
        message += "\\n\\n" + "\\n\\n".join(periodic_reports)
    state["pending_notifications"].append({
        "id": datetime.now(KST).isoformat(),
        "message": message,
    })
    # Bound disk usage if Telegram is unavailable for an extended period.
    if len(state["pending_notifications"]) > 50:
        dropped = len(state["pending_notifications"]) - 50
        state["pending_notifications"] = state["pending_notifications"][-50:]
        print(f"OUTBOX_WARNING: 오래된 알림 {dropped}건을 대기열 한도로 제거")
    save_state(state)
    flush_pending_notifications(state)

    elapsed = time.monotonic() - started
    print(
        f"SCAN_SUCCESS checked={checked} errors={errors} "
        f"candidates={sum(len(v) for v in groups.values())} "
        f"positions={len(state['positions'])} elapsed={elapsed:.1f}s"
    )


if __name__ == "__main__":
    main()
