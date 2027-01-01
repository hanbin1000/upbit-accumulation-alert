"""Offline, no-lookahead candle replay for validating paper strategy signals.

Candles are chronological (oldest first). A signal on candle i fills at
candle i+1 open. Stop wins if a candle touches both stop and a profit target.
The default exit plan mirrors the live PAPER engine: sell half at +3%, then
close the remainder at +6%. All fills include fees and adverse slippage.
"""
from __future__ import annotations

import math


def _number(value, field):
    # bool is a subclass of int in Python, but True/False are never valid
    # prices, capital amounts, percentages, or transaction-cost inputs.
    if isinstance(value, bool):
        raise ValueError(f"invalid {field}")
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
    target1_pct=None,
    target1_fraction=0.5,
):
    """Replay close-of-bar signals with next-open fills and partial profit taking.

    Only one position may be open. A signal is acted on at the next candle open.
    The first target sells target1_fraction of the original position; the final
    target closes the remainder. Completed trades aggregate all exit legs into
    one lifecycle, while exit_legs exposes the individual simulated fills.
    An open remainder is marked to market, not force-closed, at the final bar.
    """
    cash = _number(starting_cash, "starting_cash")
    fraction = _number(position_fraction, "position_fraction")
    stop_pct = _number(stop_pct, "stop_pct")
    target_pct = _number(target_pct, "target_pct")
    fee_rate = _number(fee_rate, "fee_rate")
    slippage_rate = _number(slippage_rate, "slippage_rate")
    target1_fraction = _number(target1_fraction, "target1_fraction")
    if target1_pct is None:
        target1_pct = min(0.03, target_pct * 0.5)
    target1_pct = _number(target1_pct, "target1_pct")

    if cash <= 0 or not 0 < fraction <= 1:
        raise ValueError("cash must be positive and position_fraction in (0, 1]")
    if not 0 < stop_pct < 1 or not 0 < target1_pct < target_pct:
        raise ValueError("require 0 < stop_pct < 1 and 0 < target1_pct < target_pct")
    if not 0 < target1_fraction < 1:
        raise ValueError("target1_fraction must be in (0, 1)")
    if not 0 <= fee_rate < 1 or not 0 <= slippage_rate < 1:
        raise ValueError("fee/slippage must be in [0, 1)")
    if len(signals) != len(candles):
        raise ValueError("signals length must match candles")

    position = None
    trades, exit_legs, equity_curve = [], [], []
    peak, max_drawdown_pct = cash, 0.0

    def execute_exit(raw_price, reason, index, quantity):
        nonlocal cash, position
        quantity = min(float(quantity), position["quantity"])
        fraction_closed = quantity / position["quantity"]
        allocated_cost = position["remaining_cost"] * fraction_closed
        fill = raw_price * (1 - slippage_rate)
        gross = quantity * fill
        proceeds = gross * (1 - fee_rate)
        pnl = proceeds - allocated_cost
        cash += proceeds
        position["quantity"] -= quantity
        position["remaining_cost"] -= allocated_cost
        position["realized_pnl"] += pnl
        position["exit_legs"].append({
            "exit_index": index,
            "requested_price": raw_price,
            "exit_price": fill,
            "quantity": quantity,
            "allocated_cost": allocated_cost,
            "proceeds": proceeds,
            "pnl": pnl,
            "reason": reason,
        })
        exit_legs.append({
            "entry_index": position["entry_index"],
            "exit_index": index,
            "reason": reason,
            "exit_price": fill,
            "quantity": quantity,
            "allocated_cost": allocated_cost,
            "proceeds": proceeds,
            "pnl": pnl,
        })

    def finish_position(index, reason):
        nonlocal position
        spent = position["spent"]
        pnl = position["realized_pnl"]
        proceeds = sum(leg["proceeds"] for leg in position["exit_legs"])
        trade = {
            "entry_index": position["entry_index"],
            "exit_index": index,
            "entry_price": position["fill_price"],
            "exit_price": position["exit_legs"][-1]["exit_price"],
            "spent": spent,
            "proceeds": proceeds,
            "pnl": pnl,
            "return_pct": pnl / spent * 100,
            "reason": reason,
            "exit_legs": list(position["exit_legs"]),
        }
        trades.append(trade)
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
                    "remaining_cost": budget,
                    "stop": fill * (1 - stop_pct),
                    "target1": fill * (1 + target1_pct),
                    "target": fill * (1 + target_pct),
                    "target1_done": False,
                    "realized_pnl": 0.0,
                    "exit_legs": [],
                }

        if position is not None:
            stop = position["stop"]
            if op <= stop or low <= stop:
                # Conservative OHLC assumption: if stop and targets are both
                # touched within one candle, assume the stop happened first.
                execute_exit(min(op, stop), "stop", index, position["quantity"])
                finish_position(index, "stop")
            else:
                if not position["target1_done"] and high >= position["target1"]:
                    first_quantity = position["quantity"] * target1_fraction
                    execute_exit(position["target1"], "target1", index, first_quantity)
                    position["target1_done"] = True
                if position is not None and high >= position["target"]:
                    execute_exit(position["target"], "target", index, position["quantity"])
                    finish_position(index, "target")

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
        "exit_legs": exit_legs,
        "exit_leg_count": len(exit_legs),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": len(wins) / len(trades) * 100 if trades else 0.0,
        "profit_factor": gross_profit / gross_loss if gross_loss else None,
        "max_drawdown_pct": max_drawdown_pct,
        "open_position": position is not None,
        "open_position_state": ({
            "quantity": position["quantity"],
            "remaining_cost": position["remaining_cost"],
            "realized_pnl": position["realized_pnl"],
            "target1_done": position["target1_done"],
        } if position is not None else None),
        "trades": trades,
        "equity_curve": equity_curve,
    }
