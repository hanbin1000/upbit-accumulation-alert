# Upbit Bot v3 — Free-first safe build

## Status
- Existing `main.py` remains unchanged and paper-only.
- `ai_advisor.py`: free local evidence interpreter (not a hosted LLM).
- `risk_gate.py`: deterministic entry limits.
- `execution.py`: fee/slippage-aware paper adapter; live adapter is hard-locked.
- `tests/test_safety.py`: safety regression tests.

## Run tests
```bash
python -m unittest discover -s tests -v
```

## Important operating limits
- No paid hosting, paid AI API, or other paid service is required by these modules.
- The local advisor is a transparent rules-based opinion layer, not ChatGPT and not a guarantee of profit.
- The current GitHub Actions workflow is a scheduled short job, not a 24/7 process. Free GitHub Actions cannot be represented as guaranteed always-on hosting.
- The new modules are isolated and are not yet wired into the existing scanner. Do not assume their opinions currently change trades.
- Real order execution is not implemented as an active path. The live adapter always raises an error and cannot be unlocked by environment variables.
- Keep exchange API keys out of source code and repository files.
