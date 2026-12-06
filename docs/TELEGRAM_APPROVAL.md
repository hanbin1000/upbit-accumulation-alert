# Telegram paper-approval integration

The V3 scanner now uses Telegram inline buttons as a human approval gate for
new PAPER entries on the `feature/telegram-approval-gate` branch.

## Flow

1. A candidate must first pass the local advisor's BUY decision and the current
   risk gate.
2. The scanner stores a 10-minute pending request, then sends an inline
   approve/reject keyboard to the configured Telegram private chat.
3. Scheduled scans poll `getUpdates`. Callback handling requires the configured
   private chat ID, matching sender ID, a valid market/nonce pair, pending status,
   and an unexpired request.
4. The Telegram update offset and decision are persisted before callback
   acknowledgements are sent.
5. An approved request is not itself an order. On a later scan, the candidate
   must still pass the advisor, risk gate, cooldown, price-drift (<=1.5%),
   score-stability, expiry, and approved-budget checks before the PAPER broker
   can create a simulated position.
6. Rejections are not re-prompted until the original 10-minute request expires.

## Safety

- No Telegram secrets means no new entries.
- Polling errors never create implicit approvals.
- Replayed, malformed, expired, wrong-chat, wrong-sender, and wrong-nonce
  callbacks are rejected.
- The approval queue only accepts PAPER callback actions.
- The LIVE broker remains hard-locked. This feature cannot unlock live trading.
- The feature branch is under a draft pull request and is not active on the
  development scanner branch until that pull request is reviewed and merged.

## Verification

The pull request runs the full paper-engine unit suite and the focused approval
suite, including callback identity, nonce, expiry, replay, budget snapshot,
and fail-closed scanner tests.
