"""Shared-cash multi-market paper portfolio replay (research only)."""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime


def run_shared_capital_portfolio(
    candles_by_market,
    signals_by_market,
    starting_cash=1_000_000.0,
    position_fraction=0.20,
    stop_pct=0.02,
    target1_pct=0.03,
    target_pct=0.06,
    target1_fraction=0.5,
    fee_rate=0.0005,
    slippage_rate=0.001,
):
    """Replay synchronized markets against one cash pool.

    Signals are known at candle close and enter at the next candle open.
    Existing positions are exited before new entries on each timestamp.
    Simultaneous entries are ordered lexicographically by market for
    deterministic cash allocation. Missing/misaligned timestamps are rejected.
    """
    if not isinstance(candles_by_market, dict) or not candles_by_market:
        raise ValueError("candles_by_market must be a non-empty mapping")
    if not isinstance(signals_by_market, dict):
        raise ValueError("signals_by_market must be a mapping")
    markets = sorted(candles_by_market)
    if set(markets) != set(signals_by_market):
        raise ValueError("signals must be supplied for every market")
    cash = float(starting_cash)
    fraction = float(position_fraction)
    stop_pct, target1_pct, target_pct = map(float, (stop_pct, target1_pct, target_pct))
    target1_fraction, fee_rate, slippage_rate = map(float, (target1_fraction, fee_rate, slippage_rate))
    values = (cash, fraction, stop_pct, target1_pct, target_pct, target1_fraction, fee_rate, slippage_rate)
    if not all(math.isfinite(x) for x in values):
        raise ValueError("all numeric inputs must be finite")
    if cash <= 0 or not 0 < fraction <= 1:
        raise ValueError("starting_cash must be positive and position_fraction in (0, 1]")
    if not 0 < stop_pct < 1 or not 0 < target1_pct < target_pct:
        raise ValueError("invalid stop/target percentages")
    if not 0 < target1_fraction < 1 or not 0 <= fee_rate < 1 or not 0 <= slippage_rate < 1:
        raise ValueError("invalid exit fraction or transaction costs")

    timestamps = None
    for market in markets:
        candles = candles_by_market[market]
        signals = signals_by_market[market]
        if not isinstance(market, str) or not market.startswith("KRW-"):
            raise ValueError(f"invalid market: {market!r}")
        if not isinstance(candles, Sequence) or isinstance(candles, (str, bytes, bytearray)):
            raise ValueError(f"candles must be a sequence for {market}")
        if not isinstance(signals, Sequence) or isinstance(signals, (str, bytes, bytearray)):
            raise ValueError(f"signals must be a sequence for {market}")
        if len(candles) < 2 or len(signals) != len(candles):
            raise ValueError(f"invalid candle/signal length for {market}")
        if any(not isinstance(signal, bool) for signal in signals):
            raise ValueError(f"signals must contain only booleans for {market}")
        if any(not isinstance(row, Mapping) for row in candles):
            raise ValueError(f"candles must contain mapping rows for {market}")
        current_times = [row.get("timestamp") for row in candles]
        if any(not isinstance(t, str) for t in current_times):
            raise ValueError(f"missing timestamp for {market}")
        if timestamps is None:
            timestamps = current_times
        elif current_times != timestamps:
            raise ValueError("all markets must have identical synchronized timestamps")
        previous = None
        for i, row in enumerate(candles):
            try:
                stamp = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
                op, high, low, close = (float(row[k]) for k in ("open", "high", "low", "close"))
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"invalid candle {market}[{i}]") from exc
            if stamp.tzinfo is None or (previous is not None and stamp <= previous):
                raise ValueError(f"timestamps must be timezone-aware and increasing for {market}")
            previous = stamp
            if not all(math.isfinite(x) and x > 0 for x in (op, high, low, close)):
                raise ValueError(f"invalid OHLC values for {market}[{i}]")
            if high < max(op, low, close) or low > min(op, high, close):
                raise ValueError(f"invalid OHLC range for {market}[{i}]")

    positions = {}
    trades = []
    equity_curve = []
    peak = cash
    max_drawdown = 0.0
    entry_count = 0

    def close_quantity(market, raw_price, reason, index, quantity):
        nonlocal cash
        pos = positions[market]
        quantity = min(quantity, pos["quantity"])
        ratio = quantity / pos["quantity"]
        allocated_cost = pos["remaining_cost"] * ratio
        fill = raw_price * (1 - slippage_rate)
        proceeds = quantity * fill * (1 - fee_rate)
        pnl = proceeds - allocated_cost
        cash += proceeds
        pos["quantity"] -= quantity
        pos["remaining_cost"] -= allocated_cost
        pos["realized_pnl"] += pnl
        pos["legs"].append({"index": index, "reason": reason, "pnl": pnl, "proceeds": proceeds})
        if pos["quantity"] <= 1e-12:
            trades.append({
                "market": market, "entry_index": pos["entry_index"],
                "exit_index": index, "spent": pos["spent"],
                "pnl": pos["realized_pnl"],
                "return_pct": pos["realized_pnl"] / pos["spent"] * 100,
                "exit_legs": list(pos["legs"]),
            })
            del positions[market]

    for i, timestamp in enumerate(timestamps):
        # Existing positions get first claim on the candle; stop wins if both
        # stop and target are touched in the same OHLC bar.
        for market in markets:
            if market not in positions:
                continue
            candle = candles_by_market[market][i]
            pos = positions[market]
            if candle["open"] <= pos["stop"] or candle["low"] <= pos["stop"]:
                close_quantity(market, min(candle["open"], pos["stop"]), "stop", i, pos["quantity"])
                continue
            if not pos["target1_done"] and candle["high"] >= pos["target1"]:
                close_quantity(market, pos["target1"], "target1", i, pos["quantity"] * target1_fraction)
                if market in positions:
                    positions[market]["target1_done"] = True
            if market in positions and candle["high"] >= positions[market]["target"]:
                close_quantity(market, positions[market]["target"], "target", i, positions[market]["quantity"])

        # Signal from the previous completed bar enters at this bar's open.
        new_entries = []
        if i > 0:
            for market in markets:
                if market in positions or not bool(signals_by_market[market][i - 1]):
                    continue
                budget = cash * fraction
                if budget < 5000:
                    continue
                candle = candles_by_market[market][i]
                fill = candle["open"] * (1 + slippage_rate)
                quantity = budget * (1 - fee_rate) / fill
                cash -= budget
                positions[market] = {
                    "entry_index": i, "entry_price": fill, "quantity": quantity,
                    "spent": budget, "remaining_cost": budget,
                    "stop": fill * (1 - stop_pct),
                    "target1": fill * (1 + target1_pct),
                    "target": fill * (1 + target_pct),
                    "target1_done": False, "realized_pnl": 0.0, "legs": [],
                }
                new_entries.append(market)
                entry_count += 1

        # A new position can hit its stop/targets during its entry candle too.
        for market in new_entries:
            if market not in positions:
                continue
            candle = candles_by_market[market][i]
            pos = positions[market]
            if candle["open"] <= pos["stop"] or candle["low"] <= pos["stop"]:
                close_quantity(market, min(candle["open"], pos["stop"]), "stop", i, pos["quantity"])
                continue
            if candle["high"] >= pos["target1"]:
                close_quantity(market, pos["target1"], "target1", i, pos["quantity"] * target1_fraction)
                if market in positions:
                    positions[market]["target1_done"] = True
            if market in positions and candle["high"] >= positions[market]["target"]:
                close_quantity(market, positions[market]["target"], "target", i, positions[market]["quantity"])

        equity = cash
        for market, pos in positions.items():
            close = candles_by_market[market][i]["close"]
            liquidation = close * (1 - slippage_rate) * (1 - fee_rate)
            equity += pos["quantity"] * liquidation
        equity_curve.append({"timestamp": timestamp, "equity": equity, "cash": cash, "open_positions": len(positions)})
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - equity) / peak * 100)

    final_equity = equity_curve[-1]["equity"] if equity_curve else cash
    closed_pnls = [trade["pnl"] for trade in trades]
    gross_profit = sum(p for p in closed_pnls if p > 0)
    gross_loss = abs(sum(p for p in closed_pnls if p < 0))
    market_attribution = {}
    for market in markets:
        market_trades = [trade for trade in trades if trade["market"] == market]
        market_pnls = [trade["pnl"] for trade in market_trades]
        market_profit = sum(p for p in market_pnls if p > 0)
        market_loss = abs(sum(p for p in market_pnls if p < 0))
        market_attribution[market] = {
            "closed_trade_count": len(market_trades),
            "wins": sum(p > 0 for p in market_pnls),
            "losses": sum(p < 0 for p in market_pnls),
            "realized_pnl": sum(market_pnls),
            "profit_factor": market_profit / market_loss if market_loss else None,
        }
    return {
        "starting_cash": starting_cash,
        "final_equity": final_equity,
        "net_pnl": final_equity - starting_cash,
        "return_pct": (final_equity / starting_cash - 1) * 100,
        "max_drawdown_pct": max_drawdown,
        "entry_count": entry_count,
        "closed_trade_count": len(trades),
        "wins": sum(p > 0 for p in closed_pnls),
        "losses": sum(p < 0 for p in closed_pnls),
        "profit_factor": gross_profit / gross_loss if gross_loss else None,
        "market_attribution": market_attribution,
        "closed_trades": trades,
        "open_positions": {
            market: {"quantity": pos["quantity"], "remaining_cost": pos["remaining_cost"],
                     "realized_pnl": pos["realized_pnl"], "target1_done": pos["target1_done"]}
            for market, pos in positions.items()
        },
        "equity_curve": equity_curve,
        "capital_model": "one shared cash pool; concurrent positions; deterministic alphabetical entry priority",
    }
