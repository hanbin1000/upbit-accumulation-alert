"""Offline, no-lookahead candle replay for validating paper strategy signals.

Candles must be chronological (oldest first). A signal on candle i is filled at
candle i+1 open. If stop and target are both touched in one candle, stop wins.
All fills include configurable fees and adverse slippage.
"""
from __future__ import annotations

import math


def _number(value, field):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"invalid {field}") from exc
    if not math.isfinite(result):
        raise ValueError(f"non-finite {field}")
    return result


def run_backtest(
    candles,
    signals,
    starting_cash=1_000_000.0,
    position_fraction=0.20,
    stop_pct=0.02,
    target_pct=0.06,
    fee_rate=0.0005,
    slippage_rate=0.001,
):
    """Replay boolean close-of-bar signals with next-open entries.

    Only one position may be open. A new signal is ignored until the current
    position exits. Remaining open positions are marked to market, not forced
    closed, at the final candle.
    """
    cash = _number(starting_cash, "starting_cash")
    fraction = _number(position_fraction, "position_fraction")
    stop_pct = _number(stop_pct, "stop_pct")
    target_pct = _number(target_pct, "target_pct")
    fee_rate = _number(fee_rate, "fee_rate")
    slippage_rate = _number(slippage_rate, "slippage_rate")
    if cash <= 0 or not 0 < fraction <= 1:
        raise ValueError("cash must be positive and position_fraction in (0, 1]")
    if not 0 < stop_pct < 1 or target_pct <= 0:
        raise ValueError("invalid stop/target percentage")
    if not 0 <= fee_rate < 1 or not 0 <= slippage_rate < 1:
        raise ValueError("fee/slippage must be in [0, 1)")
    if len(signals) != len(candles):
        raise ValueError("signals length must match candles")

    position = None
    trades, equity_curve = [], []
    peak, max_drawdown_pct = cash, 0.0

    def close_position(raw_price, reason, index):
        nonlocal cash, position
        fill = raw_price * (1 - slippage_rate)
        gross = position["quantity"] * fill
        proceeds = gross * (1 - fee_rate)
        pnl = proceeds - position["spent"]
        cash += proceeds
        trades.append({
            "entry_index": position["entry_index"],
            "exit_index": index,
            "entry_price": position["fill_price"],
            "exit_price": fill,
            "spent": position["spent"],
            "proceeds": proceeds,
            "pnl": pnl,
            "return_pct": pnl / position["spent"] * 100,
            "reason": reason,
        })
        position = None

    for index, candle in enumerate(candles):
        if not isinstance(candle, dict):
            raise ValueError(f"candle {index} must be a mapping")
        op = _number(candle.get("open"), f"open[{index}]")
        high = _number(candle.get("high"), f"high[{index}]")
        low = _number(candle.get("low"), f"low[{index}]")
        close = _number(candle.get("close"), f"close[{index}]")
        if min(op, high, low, close) <= 0 or high < max(op, close, low) or low > min(op, close, high):
            raise ValueError(f"invalid OHLC values at candle {index}")

        # A signal is known only after its candle closes; execute no earlier
        # than the next candle's open.
        if position is None and index > 0 and bool(signals[index - 1]):
            budget = cash * fraction
            if budget >= 5000:
                fill = op * (1 + slippage_rate)
                quantity = budget * (1 - fee_rate) / fill
                cash -= budget
                position = {
                    "entry_index": index,
                    "fill_price": fill,
                    "quantity": quantity,
                    "spent": budget,
                    "stop": fill * (1 - stop_pct),
                    "target": fill * (1 + target_pct),
                }

        if position is not None:
            stop, target = position["stop"], position["target"]
            if op <= stop or low <= stop:
                # Gap-through stops fill at the worse open; otherwise at stop.
                close_position(min(op, stop), "stop", index)
            elif high >= target:
                close_position(target, "target", index)

        marked = cash
        if position is not None:
            liquidation = close * (1 - slippage_rate) * (1 - fee_rate)
            marked += position["quantity"] * liquidation
        equity_curve.append({"index": index, "equity": marked})
        peak = max(peak, marked)
        if peak > 0:
            max_drawdown_pct = max(max_drawdown_pct, (peak - marked) / peak * 100)

    pnls = [trade["pnl"] for trade in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross_profit, gross_loss = sum(wins), abs(sum(losses))
    final_equity = equity_curve[-1]["equity"] if equity_curve else cash
    return {
        "starting_cash": starting_cash,
        "final_equity": final_equity,
        "net_pnl": final_equity - starting_cash,
        "return_pct": (final_equity / starting_cash - 1) * 100,
        "closed_trades": trades,
        "closed_trade_count": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": len(wins) / len(trades) * 100 if trades else 0.0,
        "profit_factor": gross_profit / gross_loss if gross_loss else None,
        "max_drawdown_pct": max_drawdown_pct,
        "open_position": position is not None,
        "trades": trades,
        "equity_curve": equity_curve,
    }
