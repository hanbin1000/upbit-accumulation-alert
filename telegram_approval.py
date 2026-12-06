"""Telegram human-approval gate for PAPER entries; never places exchange orders."""
from datetime import datetime, timedelta, timezone
import uuid

APPROVAL_TTL_MINUTES = 10
MAX_ENTRY_DRIFT_PCT = 1.5


def _now(value=None):
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return value


def create_pending_approval(state, item, budget, token, chat_id, session, now=None):
    """Send one expiring request and deduplicate pending requests per market."""
    if not token or not chat_id:
        print("APPROVAL_BLOCKED: Telegram secrets unavailable; no paper entry")
        return None
    now = _now(now)
    approvals = state.setdefault("pending_approvals", {})
    market = item["market"]
    for approval in approvals.values():
        if approval.get("market") == market and approval.get("status") in ("pending", "rejected"):
            if now <= _now(approval.get("expires_at")):
                return approval["id"]
    approval_id = uuid.uuid4().hex[:12]
    approval = {
        "id": approval_id, "market": market, "requested_price": float(item["price"]),
        "entry_score": int(item["entry_score"]), "pattern": int(item["pattern"]),
        "budget": int(budget), "created_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=APPROVAL_TTL_MINUTES)).isoformat(),
        "status": "pending",
    }
    payload = {
        "chat_id": chat_id,
        "text": (
            "🛡️ 가상매매 승인 요청\n"
            f"종목: {market}\n기준가: {item['price']:,.8g}원\n"
            f"가상 예산: {budget:,}원\n"
            f"진입 점수: {item['entry_score']}/100 · 패턴: {item['pattern']}/100\n"
            f"유효시간: {APPROVAL_TTL_MINUTES}분\n"
            "승인 후 다음 스캔에서 가격과 위험 조건을 다시 검사합니다."
        ),
        "reply_markup": {"inline_keyboard": [[
            {"text": "✅ 가상매수 승인", "callback_data": f"paper:approve:{approval_id}"},
            {"text": "❌ 거절", "callback_data": f"paper:reject:{approval_id}"},
        ]]},
    }
    response = session.post(
        f"https://api.telegram.org/bot{token}/sendMessage", json=payload, timeout=20
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError("텔레그램 승인 요청 전송 실패: " + result.get("description", "unknown"))
    approval["message_id"] = result.get("result", {}).get("message_id")
    approvals[approval_id] = approval
    print(f"APPROVAL_REQUESTED {market} id={approval_id}")
    return approval_id


def poll_approval_updates(state, token, chat_id, session, save_state, now=None):
    """Consume callback buttons once; accept callbacks only from configured chat."""
    if not token or not chat_id:
        print("APPROVAL_POLL_SKIPPED: Telegram secrets unavailable")
        return 0
    now = _now(now)
    response = session.get(
        f"https://api.telegram.org/bot{token}/getUpdates",
        params={
            "offset": int(state.get("telegram_update_offset", 0)),
            "timeout": 0,
            "allowed_updates": '["callback_query"]',
        },
        timeout=20,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("ok"):
        raise RuntimeError("텔레그램 승인 확인 실패: " + result.get("description", "unknown"))
    changed = 0
    for update in result.get("result", []):
        update_id = int(update["update_id"])
        state["telegram_update_offset"] = max(int(state.get("telegram_update_offset", 0)), update_id + 1)
        callback = update.get("callback_query") or {}
        message = callback.get("message") or {}
        callback_chat = str((message.get("chat") or {}).get("id", ""))
        parts = callback.get("data", "").split(":")
        answer = "요청을 찾을 수 없거나 이미 처리됐습니다."
        if callback_chat == str(chat_id) and len(parts) == 3 and parts[0] == "paper":
            action, approval_id = parts[1], parts[2]
            approval = state.setdefault("pending_approvals", {}).get(approval_id)
            if approval and approval.get("status") == "pending":
                if now > _now(approval["expires_at"]):
                    approval["status"] = "expired"
                    answer = "승인 시간이 만료됐습니다. 다음 스캔에서 새 요청을 받아주세요."
                elif action in ("approve", "reject"):
                    approval["status"] = "approved" if action == "approve" else "rejected"
                    approval["decided_at"] = now.isoformat()
                    answer = "가상매수 승인 완료. 다음 스캔에서 재검증합니다." if action == "approve" else "가상매수 거절 완료."
                    changed += 1
        callback_id = callback.get("id")
        if callback_id:
            ack = session.post(
                f"https://api.telegram.org/bot{token}/answerCallbackQuery",
                json={"callback_query_id": callback_id, "text": answer}, timeout=20,
            )
            ack.raise_for_status()
    if result.get("result"):
        save_state(state)
    print(f"APPROVAL_CALLBACKS_PROCESSED: {changed}")
    return changed


def approved_for_current_candidate(state, item, now=None):
    """Return approval only while fresh and price/score remain within limits."""
    now = _now(now)
    for approval in state.setdefault("pending_approvals", {}).values():
        if approval.get("market") != item.get("market") or approval.get("status") != "approved":
            continue
        if now > _now(approval.get("expires_at")):
            approval["status"] = "expired"
            continue
        old_price = float(approval["requested_price"])
        current_price = float(item["price"])
        drift = abs(current_price / old_price - 1) * 100 if old_price > 0 else 999
        if drift > MAX_ENTRY_DRIFT_PCT or int(item["entry_score"]) < 80:
            approval["status"] = "stale"
            continue
        return approval
    return None
