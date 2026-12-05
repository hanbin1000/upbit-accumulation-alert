# Upbit Bot V3 — Free-first paper-trading build

## Current status
- V3 code is isolated on `design/always-on-ai-paper-live`; the legacy scanner remains separate.
- The default-branch launcher `.github/workflows/scan-v3.yml` runs on a five-minute schedule and checks out the V3 development branch. A real `schedule` event was verified on 2026-12-05: workflow run 47541653790 completed successfully, including tests, scanner execution, and paper-state persistence. GitHub may delay scheduled events, so this is not a guarantee of exact five-minute timing.
- The V3 scanner has successfully run from scheduled and push-triggered Actions, persisted `paper_state_v3.json`, and delivered Telegram alerts.
- V3 owns a separate virtual account starting with 1,000,000 KRW. It does not reuse the legacy scanner's `paper_state.json`.
- The current scan checks up to 30 high-turnover KRW markets and uses the latest fully closed 5-minute candle.
- Fiat-pegged stablecoin markets are excluded from new accumulation entries and from the broad-market breadth proxy (USDT, USDC, RLUSD, PYUSD, USDG, EURC, JPYC, DAI, TUSD, FDUSD, USDE). Existing paper positions continue to be managed by their configured exit rules.
- A free local rules-based advisor evaluates candidates using pattern score, entry score, volume ratio, 24-hour move, broad-market proxy, and order-book spread. This is a transparent heuristic, not ChatGPT or a hosted LLM.
- Missing or malformed market context fails closed: a candidate cannot receive a BUY decision without valid spread and market context.
- The risk gate limits the account to 5 positions, 200,000 KRW per position, at most 2 new entries per scan, and a 30,000 KRW daily loss cap. A durable daily realized-PnL ledger is persisted separately from the rolling exit-history list. A market is held out for one hour after an exit; malformed or timezone-naive exit timestamps fail closed and malformed cooldown state stops the run rather than silently resetting the ledger.
- Paper fills assume a 0.05% fee and 0.10% slippage per fill. These are simulation assumptions, not a statement of the user's exact Upbit fee tier. Dynamic-budget and fixed-200,000-KRW shadow accounts share approved signals but keep cash, sizing, exits, and equity separate. The comparison withholds any strategy conclusion until both accounts have at least 30 completed position lifecycles; reaching that threshold triggers further review, not an automatic winner.
- Equity and unrealized PnL use estimated net liquidation proceeds. Partial exits are grouped into position lifecycles for strategy review.
- Drawdown tracking starts with an initial-equity snapshot for new accounts. Older accounts without snapshots receive a clearly labeled book-value migration baseline; earlier drawdowns are not reconstructed. The all-time observed peak and maximum drawdown are persisted separately, so rotating the 2,000-row snapshot window does not erase the drawdown statistic.
- CI runs the safety suite and the complete paper-engine test suite on code changes. Check the repository Actions page for the latest run and exact test count; older run counts are not presented as current results.
- Telegram notifications are placed in a durable outbox before delivery. Successfully delivered items are removed and persisted; failed items remain queued for the next run. Delivery is at-least-once, so a network timeout after Telegram accepts a message can cause a duplicate. The queue is capped at 50 messages.
- `execution.py` keeps live trading hard-locked. `UpbitLiveBroker` always raises; environment variables cannot unlock it.

## Run tests
```bash
python -m unittest discover -s tests -v
```

## Free operation and limitations
- No paid hosting or paid AI API is required by the current build.
- GitHub Actions is a short-running scheduled job, not a guaranteed 24/7 server. Free-tier availability, queueing, and schedule timing are controlled by GitHub.
- The legacy `.github/workflows/scan.yml` on the default branch is manual-only; scheduled scanning is handled by the V3 launcher, avoiding routine duplicate legacy/V3 Telegram alerts.
- Scheduled execution has been observed, but ongoing reliability must be monitored over multiple days; a successful run does not guarantee every future schedule will execute on time.
- The current RLUSD paper position was opened before the stablecoin exclusion was added. It remains a simulation position and is managed by the existing stop/target rules; no real funds or live order were used.
- No real order execution is enabled. Any future live-trading discussion requires a separate safety review and the user's explicit authorization.
- Keep exchange API keys and Telegram secrets out of source files, commits, and chat messages.
