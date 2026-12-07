# Scanner / Historical Replay Parity

## Purpose

Keep the duplicated candidate-score formula in `main.py` and
`historical_backtest.py` from silently drifting. The automated parity test
runs both implementations over boundary values for volume ratio, candle close
location, momentum, turnover, and bullish/bearish candles.

## Verified parity scope

- Pattern score and entry score use the same formula and Python rounding.
- Tested values include the 1.5x / 2.0x volume boundaries, 0.55 / 0.65
  candle-location boundaries, momentum band boundaries, turnover score cap,
  and bullish/bearish cases.
- This is formula parity only. It does not establish that historical inputs
  reproduce every live market-data input or that the strategy is profitable.

## Known live-versus-replay differences

1. **24-hour momentum:** the live scanner uses Upbit ticker
   `signed_change_rate`; historical replay estimates the same concept from
   the close 288 five-minute candles apart. These can differ around candle
   boundaries and during missing-bar periods.
2. **24-hour turnover:** live uses ticker `acc_trade_price_24h`; replay sums
   candle turnover over its rolling 288-bar window. The values are an
   approximation, not guaranteed byte-for-byte identical.
3. **Market context:** live entry decisions additionally use current order-book
   spread, broad-market regime, BTC multi-timeframe context, advisor output,
   cooldowns, current portfolio state, and Telegram approval. Historical
   signal replay does not reproduce all of these gates.
4. **Execution timing:** replay confirms a signal at a completed candle close
   and fills at the next candle open. Live scans use the latest closed 5-minute
   candle for the signal, but the subsequent approval/revalidation and actual
   paper fill happen on a later scheduled scan, not necessarily the immediate
   next candle open.

## Research interpretation

A passing parity test only protects the score formula from drift. It does not
validate the full live/replay pipeline, and it is not evidence of positive
expected returns. Keep the strategy in paper-only mode and retain the live
execution hard lock until separate, pre-registered out-of-sample evidence
meets the research gate.
