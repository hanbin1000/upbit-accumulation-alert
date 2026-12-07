# Scanner / Historical Replay Parity

## Purpose and current implementation

The live scanner and historical replay import the same canonical helpers from
`scoring.py`:

- `score_candidate(...)` is the single source for pattern and entry scores.
- `classify_candidate(...)` is the single source for candidate categories,
  including the volume-spike fallback category.

This prevents the two paths from silently drifting on the scoring formula or
the category boundaries. It does **not** make the complete live and historical
decision pipelines identical.

## Automated checks

- The score parity test compares the live and replay wrappers against the
  canonical helper over 1,800 combinations of volume ratio, candle close
  position, momentum, turnover, and bullish/bearish candle state.
- Category tests cover the 1.5x and 2.0x volume thresholds, 0.55 and 0.65
  close-position boundaries, bullish classifications, and the bearish /
  lower-close-position volume-spike fallback.
- Historical feature tests verify the documented 288-bar turnover window:
  the signal candle and preceding 287 candles are included; the close from
  288 bars earlier is the 24-hour momentum reference.
- A future-mutation test changes all candles after a signal candle and checks
  that the earlier signal details remain unchanged.
- The replay validates strictly increasing, unique candle timestamps.

These are deterministic unit tests. They are not evidence that the strategy
has positive expected returns.

## Remaining live-versus-replay differences

1. **24-hour momentum input:** live uses the current Upbit ticker
   `signed_change_rate`; replay estimates it from the close 288 five-minute
   candles apart. The ticker is a rolling exchange statistic, while the replay
   proxy is candle-close based. They can differ at candle boundaries and when
   candles are missing.
2. **24-hour turnover input:** live uses ticker
   `acc_trade_price_24h`; replay sums candle turnover over its rolling
   288-bar window. The aggregation windows and update timing are not guaranteed
   to match exactly.
3. **Volume baseline:** live requests 22 five-minute candles, ignores the
   still-forming newest candle, and compares the latest closed candle with the
   20 preceding closed candles. Replay uses the same 20-prior-bar concept on
   its normalized completed-candle series; data gaps can still make the
   effective wall-clock interval differ.
4. **Market context and approval:** live additionally applies current order-book
   spread, broad-market regime, BTC multi-timeframe context, advisor output,
   cooldowns, portfolio state, risk limits, and Telegram approval. Historical
   signal replay does not reproduce all these gates.
5. **Execution timing:** replay confirms a signal at a completed candle close
   and fills at the next candle open. Live paper entries occur only after the
   approval is received and a later scheduled scan revalidates the candidate;
   the fill therefore need not be at the immediate next candle open.

## Research decision

The latest inspected historical report remains negative on absolute returns:
the shared-capital replay returned -19.10% with 23.79% maximum drawdown. The
independent-account equal-weight result was -9.45%; it is not a shared account
return. The tested repeated walk-forward configurations also failed the
research gate. Relative outperformance versus a falling buy-and-hold benchmark
must not be described as profitability.

Keep the engine in paper-only mode. A passing parity test only protects the
specific behavior it tests. Do not promote parameters or enable live execution
without pre-registered, sufficiently large, untouched out-of-sample evidence
that meets every market-level research criterion.
