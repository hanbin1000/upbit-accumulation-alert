"""Fail-closed primitives for Telegram paper-trade approval callbacks.

This module does not execute trades or unlock LIVE execution. Telegram updates
are consumed with a durable update_id offset so a restarted scheduled scanner
does not repeatedly process the same callback.
"""
from datetime import datetime, timezone
import hmac
import re

_CALLBACK_RE = re.compile(r"^paper:(approve|reject):([A-Z0-9-]{3,24}):([a-f0-9]{12})$")


def approval_keyboard(market, nonce):
    """Return Telegram inline keyboard markup for one pending PAPER candidate."""
    if not isinstance(market, str) or not re.fullmatch(r"[A-Z0-9-]{3,24}", market):
        raise ValueError("invalid market")
    if not isinstance(nonce, str) or not re.fullmatch(r"[a-f0-9]{12}", nonce):
        raise ValueError("invalid nonce")
    return {
        "inline_keyboard": [[
            {"text": "가상매수 승인", "callback_data": f"paper:approve:{market}:{nonce}"},
            {"text": "거절", "callback_data": f"paper:reject:{market}:{nonce}"},
        ]]
    }


def apply_approval_callback(state, callback_query, expected_chat_id, now=None):
    """Validate a private-chat callback and update one pending paper approval."""
    now = now or datetime.now(timezone.utc)
    message = callback_query.get("message") or {}
    chat = message.get("chat") or {}
    sender = callback_query.get("from") or {}
    chat_id = str(chat.get("id", ""))
    sender_id = str(sender.get("id", ""))

    # Require a private conversation where user ID equals configured chat ID.
    if chat.get("type") != "private" or chat_id != str(expected_chat_id) or sender_id != chat_id:
        return "승인 거부: 등록된 개인 채팅에서만 가능합니다."

    match = _CALLBACK_RE.fullmatch(str(callback_query.get("data", "")))
    if not match:
        return "승인 거부: 잘못된 요청입니다."

    action, market, nonce = match.groups()
    pending = state.setdefault("pending_approvals", {})
    if not isinstance(pending, dict):
        return "승인 거부: 대기열 상태가 잘못되었습니다."
    item = pending.get(market)
    if not isinstance(item, dict) or item.get("status") != "pending":
        return "요청이 없거나 이미 처리되었습니다."
    stored_nonce = item.get("nonce")
    if not isinstance(stored_nonce, str) or not hmac.compare_digest(stored_nonce, nonce):
        return "승인 거부: 요청 확인값이 일치하지 않습니다."

    try:
        expires_at = datetime.fromisoformat(item["expires_at"].replace("Z", "+00:00"))
        if expires_at.tzinfo is None:
            return "승인 거부: 만료 시각 정보가 잘못되었습니다."
    except (KeyError, TypeError, ValueError):
        return "승인 거부: 만료 시각 정보가 잘못되었습니다."
    if now >= expires_at:
        item["status"] = "expired"
        return "요청이 만료되었습니다. 최신 신호를 기다려 주세요."

    item["status"] = "approved" if action == "approve" else "rejected"
    item["decided_at"] = now.isoformat()
    item["decided_by"] = sender_id
    return "가상매수 승인 완료" if action == "approve" else "가상매수 거절 완료"


def process_telegram_updates(state, updates, expected_chat_id, now=None):
    """Apply ordered Telegram updates and persist the next offset in state.

    Every update_id is consumed, including malformed/non-callback updates, so a
    bad update cannot permanently block the queue. The caller MUST save state
    before acknowledging callbacks to Telegram. This function never executes
    a trade; approved markets still require fresh scanner and risk-gate checks.
    """
    now = now or datetime.now(timezone.utc)
    if not isinstance(updates, list):
        raise ValueError("Telegram updates must be a list")

    offset = state.get("telegram_update_offset", 0)
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("telegram_update_offset must be a non-negative integer")

    acknowledgements = []
    approved_markets = []
    ordered = sorted(
        (item for item in updates if isinstance(item, dict)),
        key=lambda item: item.get("update_id", -1)
        if isinstance(item.get("update_id"), int) and not isinstance(item.get("update_id"), bool)
        else -1,
    )
    for update in ordered:
        update_id = update.get("update_id")
        if isinstance(update_id, bool) or not isinstance(update_id, int) or update_id < 0:
            continue
        if update_id < offset:
            continue

        callback = update.get("callback_query")
        if isinstance(callback, dict):
            answer = apply_approval_callback(state, callback, expected_chat_id, now)
            callback_id = callback.get("id")
            if isinstance(callback_id, str) and callback_id:
                acknowledgements.append({"callback_query_id": callback_id, "text": answer})
            data = str(callback.get("data", ""))
            match = _CALLBACK_RE.fullmatch(data)
            if match and match.group(1) == "approve" and answer == "가상매수 승인 완료":
                approved_markets.append(match.group(2))

        offset = max(offset, update_id + 1)

    state["telegram_update_offset"] = offset
    return {
        "offset": offset,
        "acknowledgements": acknowledgements,
        "approved_markets": approved_markets,
    }
