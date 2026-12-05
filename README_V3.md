# Upbit Bot v3 — Free-first safe build

## Current status
- Development is isolated on `design/always-on-ai-paper-live`; the default `main` branch has not been changed by this V3 work.
- `main.py` uses a free local rules-based opinion layer and a deterministic risk gate before opening paper positions.
- Paper buy/sell fills now include configurable assumed costs: 0.05% fee and 0.10% slippage per fill. These are simulation assumptions, not a claim about the user's exact Upbit fee tier.
- Unrealized PnL and estimated account equity use estimated net liquidation proceeds.
- `execution.py` keeps live trading hard-locked. `UpbitLiveBroker` always raises an error; environment variables cannot unlock it.
- `tests/test_safety.py` covers the live lock, risk limits, paper fills, and advisor output.

## Run tests
```bash
python -m unittest discover -s tests -v
```

## Free operation and limitations
- No paid hosting, paid AI API, or other paid service is required for the current code.
- The advisor is a transparent local heuristic, not ChatGPT or a hosted LLM. It can be wrong and does not guarantee profit.
- The advisor currently evaluates candidate features; broad market trend and live order-book spread are not yet supplied as context.
- GitHub Actions is a scheduled short-running job, not a guaranteed 24/7 server. Free hosting availability and scheduled-run timing are subject to provider limits.
- The existing `.github/workflows/scan.yml` checks out `main`. It therefore runs the existing main-branch scanner, not this development branch. Do not merge or change the default branch until the V3 workflow and state migration are reviewed.
- Real order execution is not active or implemented as an operational path. It remains locked pending separate review and explicit user authorization.
- Keep exchange API keys out of source code and repository files. Never grant withdrawal permission to a trading key.
