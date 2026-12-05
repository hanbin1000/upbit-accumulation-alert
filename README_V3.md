# Upbit Bot v3 — Free-first safe build

## Current status
- V3 application code remains isolated on `design/always-on-ai-paper-live`. The existing `main.py` and `.github/workflows/scan.yml` on the default branch were not modified.
- A separate launcher workflow, `.github/workflows/scan-v3.yml`, has been added to the default branch. It checks out this V3 development branch and schedules the V3 paper scanner every five minutes.
- The existing legacy scanner and V3 scanner are currently both scheduled. They may send separate Telegram messages to the same chat; compare the message heading to distinguish them.
- The V3 scanner persists its dedicated `paper_state_v3.json` to this development branch. It starts with its own 1,000,000 KRW virtual cash balance and does not reuse the legacy scanner's existing `paper_state.json` positions or balance.
- `main.py` uses a free local rules-based opinion layer and a deterministic risk gate before opening paper positions.
- Paper buy/sell fills include configurable assumed costs: 0.05% fee and 0.10% slippage per fill. These are simulation assumptions, not a claim about the user's exact Upbit fee tier.
- Unrealized PnL and estimated account equity use estimated net liquidation proceeds.
- `execution.py` keeps live trading hard-locked. `UpbitLiveBroker` always raises an error; environment variables cannot unlock it.
- `tests/test_safety.py` currently contains 12 safety and accounting tests; the latest GitHub Actions test run passed all 12.

## Run tests
```bash
python -m unittest discover -s tests -v
```

## Free operation and limitations
- No paid hosting, paid AI API, or other paid service is required for the current code.
- The advisor is a transparent local heuristic, not ChatGPT or a hosted LLM. It can be wrong and does not guarantee profit.
- The advisor currently evaluates candidate features; broad market trend and live order-book spread are not yet supplied as context.
- GitHub Actions is a scheduled short-running job, not a guaranteed 24/7 server. Free hosting availability and scheduled-run timing are subject to provider limits; scheduled runs may be delayed.
- The default-branch V3 launcher is active and schedules the development-branch code every five minutes. The first scheduled V3 run and Telegram delivery still need to be verified in Actions.
- The existing `.github/workflows/scan.yml` remains unchanged and continues to run the legacy main-branch scanner. This means two scanners may run and send separate alerts until we decide, after verification, whether to keep both.
- Real order execution is not active or implemented as an operational path. It remains locked pending separate review and explicit user authorization.
- Keep exchange API keys out of source code and repository files. Never grant withdrawal permission to a trading key.
