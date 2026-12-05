# Telegram paper-approval integration notes

The V3 scanner currently opens a virtual position automatically when its local
advisor returns BUY and the risk gate approves it. Telegram messages are reports;
there is no approval/rejection callback loop yet.

telegram_approval.py adds a fail-closed foundation for that next step:
- Inline keyboard data is restricted to PAPER actions and validated market/nonce formats.
- Callbacks are accepted only from the configured private chat, with sender ID equal
  to that chat ID. Group chats are rejected.
- Only a currently pending request with a matching nonce and unexpired timestamp
  can be approved or rejected. Replays are rejected.
- The module does not place orders and is not yet called by main.py.

Required integration before advertising this feature as active:
1. Create and persist expiring pending_approvals entries for advisor-BUY candidates.
2. Include approval_keyboard() markup in the Telegram outbox message.
3. Poll Telegram getUpdates on scheduled runs, process callback queries, answer
   each callback, and persist the update offset atomically with paper state.
4. Execute only a still-valid, freshly re-evaluated PAPER candidate after approval;
   re-run the risk gate at execution time. A stale approval must never bypass current
   market/advisor/risk checks.
5. Add end-to-end tests for duplicate updates, polling failures, offset persistence,
   and restart recovery.

The live broker remains hard-locked. These callback decisions must never unlock it.
