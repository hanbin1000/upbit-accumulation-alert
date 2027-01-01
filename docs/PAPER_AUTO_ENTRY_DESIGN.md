# Paper-only automatic entry design

## Problem confirmed
The V3 scanner evaluates candidates, requires the local advisor to return BUY, and passes the deterministic risk gate. It then blocks every new primary paper position until a Telegram callback has changed the pending approval to `approved`. When the callback expires, no paper position is opened. The operational paper account therefore cannot collect trade-lifecycle evidence while approvals are left unanswered.

## Scope
This change is strictly for the simulated V3 paper account. It must not add, call, or unlock any real Upbit order endpoint. Telegram remains a notification channel for entry/exit reports, not a required manual approval dependency in paper-auto mode.

## Required behavior
1. Introduce an explicit mode switch, e.g. `PAPER_ENTRY_MODE=auto|telegram_approval`. Keep the existing Telegram approval behavior as the compatibility/default mode until the implementation and CI tests are reviewed.
2. In `auto` mode, an eligible candidate may enter the paper account only after the same fresh-scan checks currently required: local advisor BUY, `approve_entry` approval, cooldown clear, max positions, max new entries per scan, and sufficient cash.
3. Never let auto mode bypass malformed-state checks, unknown loss-history rejection, daily loss cap, consecutive-loss cap, excluded-market checks, or position sizing limits.
4. Preserve the existing dynamic-risk multiplier and simulated broker fee/slippage assumptions.
5. Persist the entry, cash debit, and an auditable paper-auto decision record atomically. A restart must not duplicate an entry. The transaction must fail closed if persistence fails.
6. Auto mode must not depend on Telegram secrets or callback polling to open a paper position. Telegram notification failure must not roll back a committed paper fill; the existing durable outbox handles retries.
7. Mark each entry with `entry_mode: "paper_auto"` and a stable unique trade ID. Keep manual-approval entries distinguishable.
8. Emit explicit audit reasons for BUY rejected, risk rejected, cooldown rejected, sizing rejected, auto entry committed, and persistence failure.

## Tests required before enabling
- Eligible BUY opens exactly one simulated position without Telegram secrets.
- WAIT/REJECT advisor outcomes never open.
- Each risk-gate rejection still blocks entry (daily loss, loss streak, max positions, malformed/unknown ledger, excluded market, low score).
- Cooldown, duplicate-market, insufficient-cash, max-new-entries-per-scan, and dynamic budget constraints remain enforced.
- Simulated entry persistence is atomic: failed save leaves in-memory state unchanged; retry/restart cannot double-debit cash or duplicate a position.
- Existing Telegram approval mode retains expiry, nonce, price-drift, score-drift, budget, and one-time-consumption checks.
- No test or code path can submit a real Upbit order.

## Rollout
Implement behind the explicit mode switch on a feature branch. Run the full unit suite and GitHub Actions. Keep this PR draft until tests and diff review pass. Only after review should the paper workflow be configured to use auto mode. Live trading remains hard-locked and out of scope.
