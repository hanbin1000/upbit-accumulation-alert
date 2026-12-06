"""Persistent PAPER approval queue primitives.

This module deliberately does not execute trades or unlock LIVE execution.
The scanner integration must re-evaluate an approved market against fresh data
and rerun the risk gate before calling the PAPER broker.
"""
from datetime import datetime, timedelta, timezone
import secrets
import re

from telegram_approval import approval_keyboard

_MARKET_RE = re.compile(r"^[A-Z0-9-]{3,24}$")
_MAX_TTL_SECONDS = 30 * 60


def create_pending_approval(state, market, candidate, now=None, ttl_seconds=600):
    """Create one expiring approval request; never replace an active request."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if not isinstance(market, str) or not _MARKET_RE.fullmatch(market):
        raise ValueError("invalid market")
    if not isinstance(candidate, dict) or candidate.get("market") != market:
        raise ValueError("candidate market mismatch")
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int):
        raise ValueError("ttl_seconds must be an integer")
    if not 1 <= ttl_seconds <= _MAX_TTL_SECONDS:
        raise ValueError("ttl_seconds out of range")

    pending = state.setdefault("pending_approvals", {})
    if not isinstance(pending, dict):
        raise ValueError("pending_approvals must be an object")

    existing = pending.get(market)
    if isinstance(existing, dict) and existing.get("status") == "pending":
        try:
            expiry = datetime.fromisoformat(existing["expires_at"].replace("Z", "+00:00"))
            if expiry.tzinfo is not None and now < expiry:
                return None
        except (KeyError, TypeError, ValueError):
            # A malformed old entry is not silently overwritten.
            raise ValueError("existing pending approval has invalid expiry")

    nonce = secrets.token_hex(6)
    expires_at = now + timedelta(seconds=ttl_seconds)
    entry = {
        "nonce": nonce,
        "status": "pending",
        "created_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "candidate": {
            key: candidate[key]
            for key in ("market", "price", "entry_score", "pattern", "stop", "target1", "target2", "budget")
            if key in candidate
        },
    }
    pending[market] = entry
    return {
        "entry": entry,
        "reply_markup": approval_keyboard(market, nonce),
    }


def expire_pending_approvals(state, now=None):
    """Mark expired pending requests; return the markets newly expired."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    pending = state.setdefault("pending_approvals", {})
    if not isinstance(pending, dict):
        raise ValueError("pending_approvals must be an object")
    expired = []
    for market, item in pending.items():
        if not isinstance(item, dict) or item.get("status") != "pending":
            continue
        try:
            expiry = datetime.fromisoformat(item["expires_at"].replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        if now >= expiry:
            item["status"] = "expired"
            expired.append(market)
    return expired
