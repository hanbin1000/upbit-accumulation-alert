# V3 Research Gate Remediation Plan

## Status (2026-12-07)

The latest 50,000-candle research run is a rejection, not a strategy approval.

Observed results:
- Shared-capital portfolio: -19.31% return, 23.79% maximum drawdown.
- Repeated shared-capital walk-forward: every tested configuration failed the research gate.
- Best average fold return among the tested trend configurations was still negative (-0.90%).
- The 70/30 future segment remained negative for every tested BTC 24h threshold.
- Baseline per-market profit factors were below 1.0.
- Higher transaction-cost scenarios materially worsened returns.

The separate live paper scanner run completed its safety tests and scan successfully. It checked 30 markets, reported zero scan errors, found two candidates, and held zero positions. This is operational health only; it is not evidence of strategy profitability.

## Decision

Keep live exchange orders disabled. Do not promote any parameter set based on the current sample. Continue only with isolated paper trading and research.

## Next research sequence

1. **Reconcile the simulator with the scanner.** Build parity tests for candidate eligibility, closed-candle timing, score thresholds, BTC/market regime inputs, position sizing, staged exits, and fees. Record every intentional approximation in the JSON report.
2. **Use a longer, multi-regime sample.** Extend beyond the current roughly six-month window where API availability permits; include rising, falling, and sideways periods. Keep timestamps and missing-bar diagnostics in the report.
3. **Prevent parameter mining.** Define a small hypothesis set before running it. Keep a final untouched chronological holdout and do not tune against it. Report all tested configurations, not only the winner.
4. **Add robust baselines.** Compare against cash/no-trade, buy-and-hold, and a simple trend-following baseline under identical costs and timestamps.
5. **Report uncertainty and concentration.** Include per-fold/per-market trade counts, confidence intervals or bootstrap ranges where valid, exposure, turnover, and contribution from the largest winning trades.
6. **Enforce promotion criteria.** Require positive net return after costs on the untouched holdout, profit factor above 1, controlled drawdown, adequate completed lifecycle count per market, and no single fold carrying the result. Passing permits more paper observation only.
7. **Preserve operational safeguards.** Keep approval checks fail-closed, persist paper state, and keep real-order credentials/actions unavailable to the research workflow.

## Important interpretation

A lower loss than buy-and-hold during a falling sample is relative downside protection, not a profitable strategy. A small number of favorable trades or a favorable filter sensitivity result is not sufficient evidence. No future return is guaranteed.
