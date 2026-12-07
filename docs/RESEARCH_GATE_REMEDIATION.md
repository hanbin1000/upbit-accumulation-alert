# V3 Research Gate Remediation Plan

## Status (2026-12-07)

The latest completed 50,000-candle research run is a rejection, not a strategy approval.

Latest artifact results:
- Three independent market accounts: equal-weight average strategy return -9.45%, versus buy-and-hold -33.90%; this is relative downside reduction, not profitability.
- Shared-capital portfolio: -19.10% return, 23.79% maximum drawdown (final equity 808,955 KRW from 1,000,000 KRW).
- Repeated shared-capital walk-forward: all tested configurations failed the research gate. The best average fold return was still negative (-0.82%).
- The 70/30 future segment remained negative for every tested BTC 24h threshold; all per-market profit factors were below 1.0.
- Baseline per-market profit factors were 0.48-0.59.
- At 2x transaction costs, equal-weight strategy return deteriorated to -13.90%; at 3x, -19.77%.

The latest candidate-classification parity change shares one classifier between the live scanner and historical replay. A bounded, secret-free JSONL audit trail now records each market reaching the five-minute scanner, including rejected candidates, the exact ticker fields, latest closed candle, calculated features, shared scores, and rejection reason. The V3 manual workflow uploads the audit as a 30-day artifact and persists the rolling file with paper state. Unit tests verify the closed-candle selection, audit retention, and scanner integration. The latest safety and paper-engine test runs completed successfully. Historical replay completed and its report artifact was reviewed.

## Decision

Keep live exchange orders disabled. Do not promote any parameter set based on the current sample. Continue only with isolated paper trading and research.

## Next research sequence

1. **Reconcile the simulator with the scanner.** The first live-input audit trail is implemented for ticker/candle features and candidate classification. Next, compare collected audit rows with replay features, then extend parity coverage to BTC/market regime inputs, position sizing, staged exits, and fees. Record every intentional approximation in the JSON report.
2. **Use a longer, multi-regime sample.** Extend beyond the current roughly six-month window where API availability permits; include rising, falling, and sideways periods. Keep timestamps and missing-bar diagnostics in the report.
3. **Prevent parameter mining.** Define a small hypothesis set before running it. Keep a final untouched chronological holdout and do not tune against it. Report all tested configurations, not only the winner.
4. **Add robust baselines.** Compare against cash/no-trade, buy-and-hold, and a simple trend-following baseline under identical costs and timestamps.
5. **Report uncertainty and concentration.** Include per-fold/per-market trade counts, confidence intervals or bootstrap ranges where valid, exposure, turnover, and contribution from the largest winning trades.
6. **Enforce promotion criteria.** Require positive net return after costs on the untouched holdout, profit factor above 1, controlled drawdown, adequate completed lifecycle count per market, and no single fold carrying the result. Passing permits more paper observation only.
7. **Preserve operational safeguards.** Keep approval checks fail-closed, persist paper state, and keep real-order credentials/actions unavailable to the research workflow.

## Important interpretation

A lower loss than buy-and-hold during a falling sample is relative downside protection, not a profitable strategy. A small number of favorable trades or a favorable filter sensitivity result is not sufficient evidence. No future return is guaranteed.
