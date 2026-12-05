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
- `.github/workflows/scan-v3.yml` is prepared to run the V3 paper scanner every five minutes and persist `paper_state.json` on this development branch. Its manual `workflow_dispatch` can be used on this branch.
- Important GitHub limitation: scheduled workflows run only when the workflow file exists on the repository's default branch. Therefore the five-minute schedule in `scan-v3.yml` is NOT active while it exists only on this development branch. Activating it requires a deliberate deployment step on the default branch; `main` remains unchanged for now.
- The existing `.github/workflows/scan.yml` checks out `main`, so it runs the existing main-branch scanner, not this V3 development branch.
- Real order execution is not active or implemented as an operational path. It remains locked pending separate review and explicit user authorization.
- Keep exchange API keys out of source code and repository files. Never grant withdrawal permission to a trading key.
