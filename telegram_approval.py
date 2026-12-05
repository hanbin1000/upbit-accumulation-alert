"""Fail-closed primitives for Telegram paper-trade approval callbacks.

This module is intentionally not wired into the scanner yet. The next integration
step must persist pending_approvals and poll getUpdates before allowing any paper
entry. Live execution must never consume these approvals.
"""
from datetime import datetime, timezone
import hmac
import re

_CALLBACK_RE = re.compile(r"^paper:(approve|reject):([A-Z0-9-]{3,24}):([a-f0-9]{12})$")


def approval_keyboard(market, nonce):
    """Return Telegram inline_keyboard markup for one pending PAPER candidate."""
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
    """Validate a private-chat callback and update one pending paper approval.

    Returns a short callback acknowledgement. Invalid, expired, replayed, or
    foreign-chat callbacks are rejected without changing state.
    """
    now = now or datetime.now(timezone.utc)
    message = callback_query.get("message") or {}
    chat = message.get("chat") or {}
    sender = callback_query.get("from") or {}
    chat_id = str(chat.get("id", ""))
    sender_id = str(sender.get("id", ""))

    # Require a private conversation where the user ID equals the configured
    # chat ID. Group chats are deliberately unsupported until separately secured.
    if chat.get("type") != "private" or chat_id != str(expected_chat_id) or sender_id != chat_id:
        return "승인 거부: 등록된 개인 채팅에서만 가능합니다."

    match = _CALLBACK_RE.fullmatch(str(callback_query.get("data", "")))
    if not match:
        return "승인 거부: 잘못된 요청입니다."

    action, market, nonce = match.groups()
    pending = state.setdefault("pending_approvals", {})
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
