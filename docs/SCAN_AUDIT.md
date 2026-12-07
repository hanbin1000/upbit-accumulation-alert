# V3 Live Scan Audit Trail

## What is recorded

The V3 paper scanner appends one JSON Lines record for each market passed to
`scan_market` (the scanner's earlier universe, turnover, and 24-hour-change
filters run before this point). Each record contains:

- UTC scan time and market code
- the ticker's trade price, 24-hour signed change, and 24-hour traded value
- the latest fully closed five-minute candle (never the still-forming candle)
- average volume over the preceding 20 completed candles and the resulting
  volume ratio
- candle close position, bullish/bearish flag, shared scores, candidate class,
  eligibility, and a machine-readable rejection reason

The audit deliberately stores only the fields needed to reproduce the scanner
feature calculation. It does not store Telegram tokens, chat identifiers,
approval nonces, credentials, or complete API responses.

The first scheduled audit surfaced newly listed KRW-USDS and KRW-USD1 markets
that were missing from the static stablecoin denylist. Both were added to the
excluded-market set. KRW-STABLE is a separate volatile token and remains eligible
for normal screening; it is not excluded merely because its ticker contains the
word “STABLE”.

## Retention and retrieval

- File: `scan_audit_v3.jsonl`
- Format: one UTF-8 JSON object per line
- Maximum local file size: 2,000,000 bytes; oldest complete lines are discarded
  when the limit is exceeded.
- The V3 manual workflow uploads the file as a 30-day Actions artifact and also
  persists the bounded rolling file to the development branch alongside paper
  state.

A workflow run with no eligible candidates can still produce audit rows because
rejected scans are recorded with reasons. A market filtered out before the
five-minute candle request is not represented; that universe-level exclusion
must be considered when interpreting the sample.

## Reproduction limits

The record captures the ticker values and closed candle used by the scanner at
scan time. It does not claim those ticker statistics equal a rolling sum over
exactly 288 historical candles. It also does not reconstruct later advisor,
order-book, market-regime, Telegram approval, portfolio, or delayed-fill
decisions. Those remain separate live execution gates.

The audit is evidence for comparing inputs and feature calculations, not a
strategy performance claim. Continue paper-only operation; real exchange
orders remain disabled.

## Offline consistency replay

Run `python audit_replay_check.py scan_audit_v3.jsonl` to re-calculate the
shared score and candidate class from each row's stored features, verify the
closed-candle close-position/bullish fields, and summarize rejection reasons.
The command exits non-zero if it finds malformed JSON or a reproducibility
mismatch. Early validation rejections that intentionally lack complete candle
features are counted by reason but are not replayable. This is a consistency
check of recorded derived values, not a historical price replay or a profitability
assessment.

## Per-run paper-account report

Each scheduled or manual scanner run also executes `paper_run_report.py` and
uploads `paper_run_report.json` as a 30-day Actions artifact. The workflow
summary includes:

- latest saved marked-to-market equity and return relative to starting equity
- realized P&L summed from the exit ledger, exit-record count, and an estimated
  completed-position count (open lifecycles with a trade ID are excluded)
- open position symbols and Telegram approval status counts
- daily loss-limit usage and remaining allowance, consecutive completed losing lifecycles, recorded maximum drawdown, and remaining position slots
- candidate classifications from the newest scan batch, grouped by scan
  timestamps within a 60-second window

The report also surfaces the configured deterministic risk limits as telemetry; it does not replace the engine's entry-time risk gate. Missing daily P&L is shown as unavailable rather than treated as zero. The report deliberately distinguishes the latest equity snapshot from realized
P&L. It is a virtual-account operational summary, not a profitability claim or
a substitute for the historical walk-forward research gate. A candidate in the
audit is not an approved entry; Telegram approval and the downstream risk gates
remain mandatory.
