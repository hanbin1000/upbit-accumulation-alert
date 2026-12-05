# Upbit Accumulation Bot v3 — Architecture Plan

## User-approved operating choices

- Hosting priority: free tier first.
- Build scope: paper trading and live-trading capability are developed together.
- Safety default: live order execution remains locked. No real order can be sent until the owner explicitly enables it after paper-trading validation.
- Notifications: Telegram reports decisions, simulated orders, live-order attempts/results, health checks, and errors.

## Existing repository baseline

- `main.py` is a one-shot scanner using Upbit REST endpoints.
- It scans up to 30 high-turnover KRW markets, scores 5-minute candles, and runs a paper portfolio.
- Paper state is currently stored in `paper_state.json`.
- `.github/workflows/scan.yml` runs manually or every five minutes and commits the paper state.
- There is no AI decision layer, always-on process, persistent database, or live-order adapter yet.

## Target architecture

1. **Market data**
   - Upbit REST polling first; add WebSocket ticker/order-book stream after stable baseline.
   - Normalize market data and timestamps; reject stale or incomplete data.
   - Respect Upbit rate limits and use bounded retries/backoff.

2. **Strategy/rules engine**
   - Preserve the existing accumulation-candidate logic as one evidence source.
   - Add trend, volatility, spread/liquidity, market-wide direction, and abnormal-move checks.
   - Return structured evidence and candidate levels; never treat a score as a guaranteed probability.

3. **AI opinion layer**
   - Optional OpenAI API call, separate from the ChatGPT subscription.
   - Input: normalized market snapshot, rule-engine evidence, open positions, recent trades, and risk state.
   - Output must be schema-validated: `BUY`, `WAIT`, or `REJECT`, confidence, reasons, invalidation conditions, and suggested risk parameters.
   - AI is advisory. It cannot bypass deterministic risk controls, increase position limits, or issue orders directly.
   - If the API is unavailable, malformed, slow, or over budget, fail closed to `WAIT`.

4. **Risk gate**
   - Enforce per-trade budget, maximum concurrent positions, daily loss limit, max drawdown, cooldown, and market-wide circuit breaker.
   - Check available KRW, minimum order size, price tick, spread, and stale prices immediately before any order.
   - Prevent duplicate orders with persistent idempotency keys and reconcile order status with Upbit before retrying.
   - Stop new entries on API errors, state/database errors, clock drift, or uncertain order status.

5. **Execution adapters**
   - `PaperBroker`: simulated fills with fee and slippage assumptions; this is the default.
   - `UpbitBroker`: real order integration, implemented but disabled by default.
   - Modes: `PAPER` (default), `LIVE_LOCKED` (live code present but blocked), `LIVE` (requires explicit owner configuration and confirmation).
   - Upbit keys must be stored only as host environment secrets; never commit keys. Use keys without withdrawal permission.
   - Live execution must use conservative limit-order handling, order reconciliation, and a kill switch. Do not assume an order filled merely because it was submitted.

6. **Persistence and recovery**
   - Move portfolio, orders, fills, decisions, cooldowns, and heartbeat into SQLite on a persistent disk (or a managed persistent database).
   - Use database transactions and backups; never reset corrupted state automatically.
   - On restart, reconcile open orders and balances before resuming entries.

7. **Telegram**
   - Send concise alerts for candidate decisions, paper/live orders, fills, partial fills, stop/target events, daily summary, service restart, heartbeat, and failures.
   - Distinguish clearly between simulated and real orders in every message.
   - Never send API secrets or full account credentials.

8. **Operations**
   - Health endpoint / heartbeat, structured logs, restart policy, and graceful shutdown.
   - Monitoring for process downtime, missed scans, stale market data, and notification failures.
   - Keep GitHub Actions as manual test/deployment helper, not as the 24/7 trading process.

## Hosting strategy: free first

- Evaluate an always-on free VM option first (for example, Oracle Cloud Always Free where eligible), with persistent disk and outbound HTTPS access.
- Do not assume a free PaaS web service is suitable: some free services sleep when idle, lose local files on restart, or have expiring databases.
- If the free VM is unavailable, unstable, or requires more setup than is reasonable, compare the cheapest always-on paid option before asking the owner to approve any spend.
- Do not create a paid resource or enter payment details on the owner's behalf.

## Development sequence

### Phase 1 — Safe foundation
- Create a separate development branch.
- Refactor configuration, logging, data access, persistence, and notification modules.
- Add automated tests for scoring, portfolio accounting, duplicate prevention, and recovery.
- Preserve the existing paper account history; migrate it carefully.

### Phase 2 — AI-assisted paper trading
- Add the AI opinion interface with strict schema validation and fail-closed behavior.
- Add fee/slippage-aware paper fills and trade journal.
- Run continuous paper mode and compare results against a rules-only baseline.
- Track win rate, expectancy, drawdown, turnover, missed/false signals, and API costs.

### Phase 3 — Live execution capability, locked
- Implement the Upbit broker behind a hard configuration gate.
- Add order reconciliation, idempotency, balance checks, kill switch, and test coverage.
- Test with mocked exchange responses; do not submit real orders.

### Phase 4 — Deployment and validation
- Deploy PAPER mode to the selected free host only after persistent storage and restart recovery tests pass.
- Verify Telegram heartbeat and recovery after forced restart.
- Run paper mode long enough to cover different market conditions; no fixed period guarantees safety.
- Present a validation report and remaining risks before asking whether to unlock live mode.

### Phase 5 — Explicit live activation (not automatic)
- Require the owner's separate confirmation.
- Start with a very small user-approved order cap and daily loss limit.
- Keep withdrawals disabled on API keys.
- Provide an immediate kill switch and a clear way to return to PAPER mode.

## Non-goals and honest limitations

- AI cannot guarantee profit or reliably identify hidden accumulation with certainty.
- A free host may have resource, uptime, storage, or account-eligibility limits.
- Continuous hosting and OpenAI API inference may incur costs; ChatGPT subscription does not include API usage.
- No live order is authorized by this architecture document.
