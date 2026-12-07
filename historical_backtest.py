"""Research-only Upbit 5-minute replay with transaction cost stress scenarios for the scanner's candle-based accumulation signal.

This is a deliberately limited research tool with chronological out-of-sample checks, not a full reproduction of the live
scanner: it replays the candle/volume signal and the shared staged-exit engine,
but only approximates BTC regime with a timestamp-aligned 24h BTC return filter; it does not simulate the full BTC/market-regime advisor, order-book spread, AI
opinion, dynamic risk sizing, multi-market ranking, or portfolio-wide limits.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from backtest import run_backtest
from portfolio_simulation import run_shared_capital_portfolio

UPBIT_CANDLES_URL = "https://api.upbit.com/v1/candles/minutes/5"
CANDLE_MINUTES = 5
MAX_API_COUNT = 200
VOLUME_LOOKBACK = 20
TURNOVER_LOOKBACK = 288
MIN_TURNOVER_KRW = 1_000_000_000
FEE_RATE = 0.0005
SLIPPAGE_RATE = 0.001


def normalize_candles(raw_rows):
    """Convert Upbit's newest-first API rows into validated oldest-first OHLCV rows."""
    by_time = {}
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        timestamp = row.get("candle_date_time_utc")
        try:
            parsed = datetime.fromisoformat(timestamp).replace(tzinfo=timezone.utc)
            candle = {
                "timestamp": parsed.isoformat(),
                "open": float(row["opening_price"]),
                "high": float(row["high_price"]),
                "low": float(row["low_price"]),
                "close": float(row["trade_price"]),
                "volume": float(row["candle_acc_trade_volume"]),
                "turnover": float(row["candle_acc_trade_price"]),
            }
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        values = [candle[k] for k in ("open", "high", "low", "close", "volume", "turnover")]
        if not all(math.isfinite(v) for v in values):
            continue
        if min(candle["open"], candle["high"], candle["low"], candle["close"]) <= 0:
            continue
        if candle["high"] < max(candle["open"], candle["close"], candle["low"]):
            continue
        if candle["low"] > min(candle["open"], candle["close"], candle["high"]):
            continue
        if candle["volume"] < 0 or candle["turnover"] < 0:
            continue
        by_time[candle["timestamp"]] = candle
    return [by_time[key] for key in sorted(by_time)]


def fetch_historical_candles(market, candle_count=3000, session=None, sleep_seconds=0.12):
    """Fetch up to candle_count completed candles, respecting Upbit's 200-row page limit."""
    if not isinstance(market, str) or not market.startswith("KRW-") or len(market) <= 4:
        raise ValueError("market must be a KRW-quoted Upbit market, e.g. KRW-BTC")
    if isinstance(candle_count, bool) or not isinstance(candle_count, int) or candle_count < 1:
        raise ValueError("candle_count must be a positive integer")
    if candle_count > 50000:
        raise ValueError("candle_count cannot exceed 50000")
    client = session or requests.Session()
    client.headers.update({"User-Agent": "Upbit-Historical-Paper-Backtest/1.0"})
    raw_rows = []
    cursor = None
    now = datetime.now(timezone.utc)

    while len(raw_rows) < candle_count:
        page_size = min(MAX_API_COUNT, candle_count - len(raw_rows))
        params = {"market": market, "count": page_size}
        if cursor:
            params["to"] = cursor
        # Upbit may temporarily rate-limit or return transient gateway errors.
        # Retry only transient failures; never silently skip a page.
        response = None
        for attempt in range(5):
            try:
                response = client.get(UPBIT_CANDLES_URL, params=params, timeout=20)
                if response.status_code not in (429, 500, 502, 503, 504):
                    response.raise_for_status()
                    break
                if attempt == 4:
                    response.raise_for_status()
                retry_after = response.headers.get("Retry-After", "")
                try:
                    wait_seconds = float(retry_after)
                except (TypeError, ValueError):
                    wait_seconds = 0.5 * (2 ** attempt)
            except (requests.Timeout, requests.ConnectionError):
                if attempt == 4:
                    raise
                wait_seconds = 0.5 * (2 ** attempt)
            time.sleep(min(8.0, max(0.25, wait_seconds)))
        if response is None:
            raise RuntimeError(f"no candle response received for {market}")
        page = response.json()
        if not page:
            break
        raw_rows.extend(page)
        oldest = min(row["candle_date_time_utc"] for row in page if "candle_date_time_utc" in row)
        cursor = oldest
        if len(page) < page_size:
            break
        if sleep_seconds:
            time.sleep(sleep_seconds)

    rows = normalize_candles(raw_rows)
    # Candle timestamps are candle-open times. Discard the current, unfinished bar.
    completed_before = now - timedelta(minutes=CANDLE_MINUTES)
    rows = [
        row for row in rows
        if datetime.fromisoformat(row["timestamp"]) <= completed_before
    ]
    return rows[-candle_count:]


def scanner_scores(volume_ratio, close_position, change_pct, turnover_24h, bullish):
    """Mirror main.py's score_candidate formula for historical candle inputs."""
    volume_score = min(35, max(0, (volume_ratio - 1) * 10))
    candle_score = close_position * 25
    if 0 <= change_pct <= 3:
        momentum = 20
    elif 3 < change_pct <= 6:
        momentum = 15
    elif -1 <= change_pct < 0:
        momentum = 10
    elif -3 <= change_pct < -1:
        momentum = 5
    else:
        momentum = 0
    money_score = min(20, turnover_24h / 5_000_000_000 * 20)
    pattern = round(volume_score + candle_score + momentum + money_score)

    entry = close_position * 40
    if bullish:
        entry += 30
    if 0 <= change_pct <= 3:
        entry += 30
    elif 3 < change_pct <= 6:
        entry += 20
    elif -3 <= change_pct < 0:
        entry += 10
    return pattern, round(min(100, entry))


def validate_candle_order(candles):
    """Reject duplicate or out-of-order bars before any rolling-window replay."""
    previous = None
    for index, row in enumerate(candles):
        if not isinstance(row, dict) or not isinstance(row.get("timestamp"), str):
            raise ValueError(f"candle {index} is missing a timestamp")
        try:
            current = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"candle {index} has an invalid timestamp") from exc
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        current = current.astimezone(timezone.utc)
        if previous is not None and current <= previous:
            raise ValueError("candles must have strictly increasing timestamps with no duplicates")
        previous = current


def build_signals(candles, min_turnover=MIN_TURNOVER_KRW, min_change_pct=None, btc_candles=None, min_btc_change_pct=None, min_1h_change_pct=None, min_4h_change_pct=None):
    """Build close-of-bar signals; run_backtest fills them at the next bar's open."""
    validate_candle_order(candles)
    btc_index_by_timestamp = {}
    if min_btc_change_pct is not None:
        if btc_candles is None:
            raise ValueError("BTC candles are required for the BTC regime filter")
        validate_candle_order(btc_candles)
        btc_index_by_timestamp = {row["timestamp"]: i for i, row in enumerate(btc_candles)}
    signals = [False] * len(candles)
    signal_details = []
    for index in range(max(VOLUME_LOOKBACK, TURNOVER_LOOKBACK), len(candles)):
        current = candles[index]
        previous = candles[index - VOLUME_LOOKBACK:index]
        average_volume = sum(row["volume"] for row in previous) / VOLUME_LOOKBACK
        if average_volume <= 0:
            continue
        volume_ratio = current["volume"] / average_volume
        high, low = current["high"], current["low"]
        if high <= low:
            continue
        close_position = (current["close"] - low) / (high - low)
        bullish = current["close"] > current["open"]
        change_pct = (current["close"] / candles[index - TURNOVER_LOOKBACK]["close"] - 1) * 100
        turnover_24h = sum(
            row["turnover"] for row in candles[index - TURNOVER_LOOKBACK + 1:index + 1]
        )
        if volume_ratio < 1.5 or turnover_24h < min_turnover:
            continue
        if min_change_pct is not None and change_pct < float(min_change_pct):
            continue
        # Completed-bar momentum filters: 12 bars ~= 1h, 48 bars ~= 4h.
        # These use only current/prior closes, so no future candle is observed.
        if min_1h_change_pct is not None:
            change_1h = (current["close"] / candles[index - 12]["close"] - 1) * 100
            if change_1h < float(min_1h_change_pct):
                continue
        if min_4h_change_pct is not None:
            change_4h = (current["close"] / candles[index - 48]["close"] - 1) * 100
            if change_4h < float(min_4h_change_pct):
                continue
        if min_btc_change_pct is not None:
            btc_index = btc_index_by_timestamp.get(current["timestamp"])
            if btc_index is None or btc_index < TURNOVER_LOOKBACK:
                continue
            btc_change = (btc_candles[btc_index]["close"] / btc_candles[btc_index - TURNOVER_LOOKBACK]["close"] - 1) * 100
            if btc_change < float(min_btc_change_pct):
                continue

        pattern, entry_score = scanner_scores(
            volume_ratio, close_position, change_pct, turnover_24h, bullish
        )
        if volume_ratio >= 2 and close_position >= 0.65 and bullish:
            category = "강한 매집 후보"
        elif volume_ratio >= 1.5 and close_position >= 0.55 and bullish:
            category = "초기 매집 의심 후보"
        else:
            continue

        # Shared risk-gate minimums from main.py; the advisor is not simulated here.
        if pattern < 60 or entry_score < 80:
            continue
        signals[index] = True
        signal_details.append({
            "index": index,
            "timestamp": current["timestamp"],
            "category": category,
            "volume_ratio": round(volume_ratio, 3),
            "change_24h_pct": round(change_pct, 3),
            "turnover_24h_krw": round(turnover_24h, 2),
            "pattern_score": pattern,
            "entry_score": entry_score,
        })
    return signals, signal_details


def calculate_buy_and_hold_benchmark(candles, starting_cash, fee_rate=FEE_RATE, slippage_rate=SLIPPAGE_RATE):
    """Return a fully-invested first-open to last-close benchmark after costs."""
    if not candles:
        raise ValueError("candles cannot be empty")
    cash = float(starting_cash)
    fee = float(fee_rate)
    slippage = float(slippage_rate)
    if not math.isfinite(cash) or cash <= 0:
        raise ValueError("starting_cash must be positive and finite")
    if not 0 <= fee < 1 or not 0 <= slippage < 1:
        raise ValueError("fee_rate and slippage_rate must be in [0, 1)")
    entry_fill = float(candles[0]["open"]) * (1 + slippage)
    exit_fill = float(candles[-1]["close"]) * (1 - slippage)
    if not math.isfinite(entry_fill) or not math.isfinite(exit_fill) or entry_fill <= 0 or exit_fill <= 0:
        raise ValueError("benchmark prices must be positive and finite")
    quantity = cash * (1 - fee) / entry_fill
    final_equity = quantity * exit_fill * (1 - fee)
    return {
        "starting_cash": cash,
        "final_equity": final_equity,
        "net_pnl": final_equity - cash,
        "return_pct": (final_equity / cash - 1) * 100,
        "entry_price": entry_fill,
        "exit_price": exit_fill,
        "fully_invested": True,
    }

def run_historical_replay(candles, starting_cash=1_000_000.0, position_fraction=0.20, min_change_pct=None, btc_candles=None, min_btc_change_pct=None, fee_rate=FEE_RATE, slippage_rate=SLIPPAGE_RATE, min_1h_change_pct=None, min_4h_change_pct=None):
    if len(candles) <= TURNOVER_LOOKBACK + 1:
        raise ValueError(
            f"at least {TURNOVER_LOOKBACK + 2} completed candles are required; got {len(candles)}"
        )
    signals, details = build_signals(candles, min_change_pct=min_change_pct, btc_candles=btc_candles, min_btc_change_pct=min_btc_change_pct, min_1h_change_pct=min_1h_change_pct, min_4h_change_pct=min_4h_change_pct)
    ohlc = [
        {"open": row["open"], "high": row["high"], "low": row["low"], "close": row["close"]}
        for row in candles
    ]
    result = run_backtest(
        ohlc,
        signals,
        starting_cash=starting_cash,
        position_fraction=position_fraction,
        stop_pct=0.02,
        target1_pct=0.03,
        target_pct=0.06,
        target1_fraction=0.5,
        fee_rate=fee_rate,
        slippage_rate=slippage_rate,
    )
    result["benchmark_buy_and_hold"] = calculate_buy_and_hold_benchmark(
        candles, starting_cash, fee_rate, slippage_rate
    )
    result["excess_return_vs_buy_and_hold_pct"] = (
        result["return_pct"] - result["benchmark_buy_and_hold"]["return_pct"]
    )
    result["signal_count"] = len(details)
    result["min_change_pct_filter"] = min_change_pct
    result["min_btc_change_pct_filter"] = min_btc_change_pct
    result["min_1h_change_pct_filter"] = min_1h_change_pct
    result["min_4h_change_pct_filter"] = min_4h_change_pct
    result["fee_rate"] = float(fee_rate)
    result["slippage_rate"] = float(slippage_rate)
    result["signal_details"] = details
    result["first_candle"] = candles[0]["timestamp"]
    result["last_candle"] = candles[-1]["timestamp"]
    result["assumptions"] = [
        "5분봉 종가에서 신호 확정, 다음 5분봉 시가에서 진입",
        "거래량 평균은 직전 20개 완성 봉 기준",
        "24시간 거래대금은 최근 288개 5분봉 거래대금 합계로 근사",
        "진입 예산은 매 진입 시점 현금의 20%로 단순화",
        "수수료 0.05%, 불리한 슬리피지 0.10%를 진입·청산마다 반영",
        "1차 +3%에서 절반 청산, 2차 +6%에서 잔량 청산, 손절 -2%",
        "BTC 24시간 수익률 프록시 필터: " + (f"{min_btc_change_pct:+.1f}% 이상" if min_btc_change_pct is not None else "미적용"),
        "완전한 시장 국면 판단, 호가 스프레드, AI 판단, 동적 예산, 다종목 동시 운용은 미포함",
        "동일 봉에서 손절과 목표가가 함께 닿으면 보수적으로 손절 우선 처리",
    ]
    return result



def run_multi_market_replay(candles_by_market, starting_cash=1_000_000.0, position_fraction=0.20, min_change_pct=None, min_btc_change_pct=None, fee_rate=FEE_RATE, slippage_rate=SLIPPAGE_RATE, min_1h_change_pct=None, min_4h_change_pct=None):
    """Replay each market independently with identical capital and execution assumptions.

    Returns per-market results plus an equal-weight average return. Capital is
    NOT shared between markets; this is a comparison harness, not a portfolio
    simulation and must not be interpreted as combined deployable equity.
    """
    if not isinstance(candles_by_market, dict) or not candles_by_market:
        raise ValueError("candles_by_market must be a non-empty mapping")
    btc_candles = candles_by_market.get("KRW-BTC")
    if min_btc_change_pct is not None and btc_candles is None:
        raise ValueError("KRW-BTC candles are required for the BTC regime filter")
    results = {}
    for market in sorted(candles_by_market):
        candles = candles_by_market[market]
        if not isinstance(market, str) or not market.startswith("KRW-"):
            raise ValueError(f"invalid market: {market!r}")
        result = run_historical_replay(
            candles, starting_cash=starting_cash, position_fraction=position_fraction,
            min_change_pct=min_change_pct, btc_candles=btc_candles,
            min_btc_change_pct=min_btc_change_pct,
            fee_rate=fee_rate, slippage_rate=slippage_rate,
            min_1h_change_pct=min_1h_change_pct,
            min_4h_change_pct=min_4h_change_pct
        )
        result["candle_count"] = len(candles)
        results[market] = result
    returns = [item["return_pct"] for item in results.values()]
    benchmark_returns = [
        item["benchmark_buy_and_hold"]["return_pct"] for item in results.values()
    ]
    return {
        "starting_cash_per_market": float(starting_cash),
        "market_count": len(results),
        "markets": results,
        "equal_weight_average_return_pct": sum(returns) / len(returns),
        "equal_weight_average_buy_and_hold_return_pct": sum(benchmark_returns) / len(benchmark_returns),
        "equal_weight_average_excess_return_pct": (
            sum(returns) / len(returns) - sum(benchmark_returns) / len(benchmark_returns)
        ),
        "capital_model": "각 종목 독립 가상계정, 종목별 동일 초기자금; 합산 포트폴리오 아님",
        "min_change_pct_filter": min_change_pct,
        "min_btc_change_pct_filter": min_btc_change_pct,
        "min_1h_change_pct_filter": min_1h_change_pct,
        "min_4h_change_pct_filter": min_4h_change_pct,
        "fee_rate": float(fee_rate),
        "slippage_rate": float(slippage_rate),
    }


def run_shared_capital_multi_market_replay(
    candles_by_market, starting_cash=1_000_000.0, position_fraction=0.20,
    fee_rate=FEE_RATE, slippage_rate=SLIPPAGE_RATE,
):
    """Align all markets to common completed bars and replay with one shared cash pool."""
    if not isinstance(candles_by_market, dict) or len(candles_by_market) < 2:
        raise ValueError("at least two markets are required for shared-capital replay")
    common = None
    for candles in candles_by_market.values():
        times = {row["timestamp"] for row in candles}
        common = times if common is None else common.intersection(times)
    common_timestamps = sorted(common or [])
    if len(common_timestamps) <= TURNOVER_LOOKBACK + 1:
        raise ValueError("not enough synchronized candles across markets")
    common_set = set(common_timestamps)
    aligned = {
        market: [row for row in candles if row["timestamp"] in common_set]
        for market, candles in candles_by_market.items()
    }
    signals_by_market = {}
    signal_counts = {}
    for market, candles in aligned.items():
        signals, details = build_signals(candles)
        signals_by_market[market] = signals
        signal_counts[market] = len(details)
    replay = run_shared_capital_portfolio(
        aligned, signals_by_market, starting_cash=starting_cash,
        position_fraction=position_fraction, fee_rate=fee_rate,
        slippage_rate=slippage_rate,
    )
    # Diagnostic sizing sweep: these are in-sample sensitivity results, not
    # an optimization rule or permission to promote a losing strategy.
    sizing_sensitivity = {}
    for fraction in (0.05, 0.10, 0.15, 0.20, 0.25):
        sized = run_shared_capital_portfolio(
            aligned, signals_by_market, starting_cash=starting_cash,
            position_fraction=fraction, fee_rate=fee_rate,
            slippage_rate=slippage_rate,
        )
        sizing_sensitivity[f"{fraction:.2f}"] = {
            "position_fraction": fraction,
            "return_pct": sized["return_pct"],
            "max_drawdown_pct": sized["max_drawdown_pct"],
            "closed_trade_count": sized["closed_trade_count"],
            "win_rate_pct": (
                sized["wins"] / sized["closed_trade_count"] * 100
                if sized["closed_trade_count"] else 0.0
            ),
            "profit_factor": sized["profit_factor"],
            "final_equity": sized["final_equity"],
        }
    replay["position_sizing_sensitivity"] = {
        "purpose": "in-sample risk-sizing diagnostic only; not a strategy optimization or deployment signal",
        "configurations": sizing_sensitivity,
    }

    # Chronological holdout: preserve the final training candle as signal context,
    # but start the shared account fresh at the first out-of-sample candle.
    split_index = int(len(common_timestamps) * 0.70)
    if split_index < 2 or split_index >= len(common_timestamps) - 1:
        raise ValueError("not enough synchronized candles for shared-capital holdout")
    oos_start = split_index - 1
    oos_candles = {
        market: candles[oos_start:]
        for market, candles in aligned.items()
    }
    oos_signals = {
        market: signals[oos_start:]
        for market, signals in signals_by_market.items()
    }
    oos_sizing = {}
    for fraction in (0.05, 0.10, 0.15, 0.20, 0.25):
        tested = run_shared_capital_portfolio(
            oos_candles, oos_signals, starting_cash=starting_cash,
            position_fraction=fraction, fee_rate=fee_rate,
            slippage_rate=slippage_rate,
        )
        oos_sizing[f"{fraction:.2f}"] = {
            "position_fraction": fraction,
            "return_pct": tested["return_pct"],
            "max_drawdown_pct": tested["max_drawdown_pct"],
            "closed_trade_count": tested["closed_trade_count"],
            "wins": tested["wins"],
            "losses": tested["losses"],
            "profit_factor": tested["profit_factor"],
            "final_equity": tested["final_equity"],
            "market_attribution": tested["market_attribution"],
        }
    replay["position_sizing_walk_forward"] = {
        "purpose": "chronological 70/30 holdout risk-sizing diagnostic; fixed fractions, no parameter selection or deployment signal",
        "train_last_candle": common_timestamps[split_index - 1],
        "test_first_candle": common_timestamps[split_index],
        "test_last_candle": common_timestamps[-1],
        "test_candle_count": len(common_timestamps) - split_index,
        "configurations": oos_sizing,
    }

    # Predeclared trend-filter comparisons use the same shared account and
    # untouched 30% holdout. These are research diagnostics, not auto-selection.
    trend_configs = {
        "baseline": (None, None),
        "1h_0.2_4h_0.5": (0.2, 0.5),
        "1h_0.5_4h_1.0": (0.5, 1.0),
        "1h_1.0_4h_2.0": (1.0, 2.0),
    }
    trend_oos = {}
    for label, (min_1h, min_4h) in trend_configs.items():
        filtered_signals = {}
        filtered_counts = {}
        for market, candles in aligned.items():
            filtered, details = build_signals(
                candles, min_1h_change_pct=min_1h,
                min_4h_change_pct=min_4h,
            )
            filtered_signals[market] = filtered[oos_start:]
            filtered_counts[market] = sum(filtered[split_index:])
        tested = run_shared_capital_portfolio(
            oos_candles, filtered_signals, starting_cash=starting_cash,
            position_fraction=position_fraction, fee_rate=fee_rate,
            slippage_rate=slippage_rate,
        )
        trend_oos[label] = {
            "min_1h_change_pct": min_1h,
            "min_4h_change_pct": min_4h,
            "position_fraction": position_fraction,
            "return_pct": tested["return_pct"],
            "max_drawdown_pct": tested["max_drawdown_pct"],
            "closed_trade_count": tested["closed_trade_count"],
            "wins": tested["wins"],
            "losses": tested["losses"],
            "profit_factor": tested["profit_factor"],
            "final_equity": tested["final_equity"],
            "signal_counts": filtered_counts,
            "market_attribution": tested["market_attribution"],
        }
    replay["shared_capital_trend_filter_walk_forward"] = {
        "purpose": "predeclared shared-capital trend-filter comparison on untouched chronological 30% holdout; no automatic promotion",
        "position_fraction": position_fraction,
        "train_last_candle": common_timestamps[split_index - 1],
        "test_first_candle": common_timestamps[split_index],
        "test_last_candle": common_timestamps[-1],
        "test_candle_count": len(common_timestamps) - split_index,
        "configurations": trend_oos,
    }
    replay.update({
        "market_count": len(aligned),
        "synchronized_candle_count": len(common_timestamps),
        "first_candle": common_timestamps[0],
        "last_candle": common_timestamps[-1],
        "signal_counts": signal_counts,
        "fee_rate": float(fee_rate),
        "slippage_rate": float(slippage_rate),
        "assumptions": [
            "모든 종목에서 공통으로 존재하는 완성 5분봉 타임스탬프만 사용",
            "하나의 현금 잔고를 공유하고 종목별 신호는 같은 시각에 경쟁",
            "동시 진입은 종목 코드 오름차순으로 처리해 재현성 확보",
            "신호 확정 다음 봉 시가 진입, 진입 봉에서도 손절/익절 검사",
            "동일 봉에서 손절과 목표가가 함께 닿으면 손절 우선",
            "미청산 포지션은 마지막 종가에서 예상 청산 비용을 반영해 평가",
            "호가 스프레드, 시장 충격, AI 판단 및 실전 주문은 미포함",
        ],
    })
    return replay



def run_repeated_shared_capital_walk_forward(
    candles_by_market, configurations=None, initial_train_fraction=0.40,
    test_fraction=0.20, fold_count=3, starting_cash=1_000_000.0,
    position_fraction=0.20, fee_rate=FEE_RATE, slippage_rate=SLIPPAGE_RATE,
):
    """Evaluate fixed signal configurations across sequential, non-overlapping future folds.

    Each fold starts with fresh simulated cash. The candle immediately before a
    test fold is retained only as execution context and its signal is disabled,
    preventing a pre-test signal from creating a test-period position.
    """
    if not isinstance(candles_by_market, dict) or len(candles_by_market) < 2:
        raise ValueError("at least two markets are required for repeated shared-capital walk-forward")
    if isinstance(fold_count, bool) or not isinstance(fold_count, int) or fold_count < 2:
        raise ValueError("fold_count must be an integer of at least 2")
    if not 0.2 <= float(initial_train_fraction) < 0.8:
        raise ValueError("initial_train_fraction must be between 0.2 and 0.8")
    if not 0.05 <= float(test_fraction) <= 0.4:
        raise ValueError("test_fraction must be between 0.05 and 0.4")
    if float(initial_train_fraction) + float(test_fraction) * fold_count > 1.0:
        raise ValueError("initial training and test folds exceed available history")
    if configurations is None:
        configurations = [
            {"name": "baseline", "min_1h_change_pct": None, "min_4h_change_pct": None},
            {"name": "1h_0.2_4h_0.5", "min_1h_change_pct": 0.2, "min_4h_change_pct": 0.5},
            {"name": "1h_0.5_4h_1.0", "min_1h_change_pct": 0.5, "min_4h_change_pct": 1.0},
            {"name": "1h_1.0_4h_2.0", "min_1h_change_pct": 1.0, "min_4h_change_pct": 2.0},
        ]

    common = None
    for market, candles in candles_by_market.items():
        if not isinstance(market, str) or not market.startswith("KRW-"):
            raise ValueError(f"invalid market: {market!r}")
        validate_candle_order(candles)
        times = {row["timestamp"] for row in candles}
        common = times if common is None else common.intersection(times)
    common_timestamps = sorted(common or [])
    if not common_timestamps:
        raise ValueError("markets have no synchronized candles")
    common_set = set(common_timestamps)
    aligned = {
        market: [row for row in candles if row["timestamp"] in common_set]
        for market, candles in candles_by_market.items()
    }
    total = len(common_timestamps)
    first_test = int(total * float(initial_train_fraction))
    fold_size = int(total * float(test_fraction))
    if first_test <= TURNOVER_LOOKBACK or fold_size < 2 or first_test + fold_size * fold_count > total:
        raise ValueError("not enough synchronized candles for requested repeated walk-forward folds")

    signals_by_config = {}
    for config in configurations:
        label = str(config["name"])
        if label in signals_by_config:
            raise ValueError(f"duplicate walk-forward configuration name: {label}")
        signals_by_config[label] = {}
        for market, candles in aligned.items():
            signals, _ = build_signals(
                candles,
                min_1h_change_pct=config.get("min_1h_change_pct"),
                min_4h_change_pct=config.get("min_4h_change_pct"),
            )
            signals_by_config[label][market] = signals

    output = {
        "purpose": "repeated chronological out-of-sample shared-capital validation; fixed configurations, fresh cash per fold, no automatic promotion",
        "initial_train_fraction": float(initial_train_fraction),
        "test_fraction": float(test_fraction),
        "fold_count": fold_count,
        "synchronized_candle_count": total,
        "configurations": {},
    }
    for config in configurations:
        label = str(config["name"])
        fold_results = []
        for fold_index in range(fold_count):
            start = first_test + fold_index * fold_size
            end = start + fold_size
            context_start = start - 1
            fold_candles = {
                market: candles[context_start:end]
                for market, candles in aligned.items()
            }
            fold_signals = {}
            for market in aligned:
                original = signals_by_config[label][market]
                # Disable the context candle's signal: only test-period signals
                # may initiate trades in this fold's fresh paper account.
                fold_signals[market] = [False] + original[start:end]
            tested = run_shared_capital_portfolio(
                fold_candles, fold_signals, starting_cash=starting_cash,
                position_fraction=position_fraction, fee_rate=fee_rate,
                slippage_rate=slippage_rate,
            )
            # Equal-weight, fully-invested buy-and-hold benchmark per market.
            # Exclude the context candle so benchmark exposure begins on the
            # first candle of the untouched test fold, matching the test window.
            benchmark_by_market = {
                market: calculate_buy_and_hold_benchmark(
                    fold_candles[market][1:], starting_cash, fee_rate, slippage_rate
                )["return_pct"]
                for market in sorted(fold_candles)
            }
            average_benchmark_return = (
                sum(benchmark_by_market.values()) / len(benchmark_by_market)
            )
            fold_results.append({
                "fold": fold_index + 1,
                "train_last_candle": common_timestamps[start - 1],
                "test_first_candle": common_timestamps[start],
                "test_last_candle": common_timestamps[end - 1],
                "test_candle_count": end - start,
                "return_pct": tested["return_pct"],
                "max_drawdown_pct": tested["max_drawdown_pct"],
                "closed_trade_count": tested["closed_trade_count"],
                "wins": tested["wins"],
                "losses": tested["losses"],
                "profit_factor": tested["profit_factor"],
                "final_equity": tested["final_equity"],
                "equal_weight_buy_and_hold_return_pct": average_benchmark_return,
                "excess_return_vs_equal_weight_buy_and_hold_pct": (
                    tested["return_pct"] - average_benchmark_return
                ),
                "buy_and_hold_return_by_market_pct": benchmark_by_market,
                "market_attribution": tested["market_attribution"],
            })
        returns = [item["return_pct"] for item in fold_results]
        total_trades = sum(item["closed_trade_count"] for item in fold_results)
        average_return = sum(returns) / len(returns)
        all_folds_pf_ok = all(
            item["profit_factor"] is not None and item["profit_factor"] >= 1.0
            for item in fold_results
        )
        positive_all_folds = all(value > 0 for value in returns)
        enough_trades = total_trades >= 30
        output["configurations"][label] = {
            "min_1h_change_pct": config.get("min_1h_change_pct"),
            "min_4h_change_pct": config.get("min_4h_change_pct"),
            "average_fold_return_pct": average_return,
            "worst_fold_return_pct": min(returns),
            "positive_folds": sum(value > 0 for value in returns),
            "total_closed_trade_count": total_trades,
            "folds": fold_results,
            "research_gate": {
                "passed": bool(enough_trades and positive_all_folds and all_folds_pf_ok),
                "enough_total_trades": enough_trades,
                "positive_return_in_every_fold": positive_all_folds,
                "profit_factor_at_least_one_in_every_fold": all_folds_pf_ok,
                "decision": "ELIGIBLE_FOR_EXTENDED_PAPER_TESTING" if enough_trades and positive_all_folds and all_folds_pf_ok else "REJECT_INSUFFICIENT_OR_UNPROFITABLE_EVIDENCE",
            },
        }
    output["research_gate_policy"] = (
        "At least 30 closed trades across folds, positive return in every untouched future fold, "
        "and PF >=1.0 in every fold. Passing only permits extended paper testing."
    )
    return output


def run_walk_forward_replay(candles_by_market, btc_thresholds=(-2.0, 0.0, 1.0, 2.0), train_fraction=0.70):
    """Chronological 70/30 split; evaluate fixed BTC filters on untouched later candles."""
    if "KRW-BTC" not in candles_by_market:
        raise ValueError("KRW-BTC candles are required for walk-forward regime testing")
    if not 0.5 <= float(train_fraction) <= 0.9:
        raise ValueError("train_fraction must be between 0.5 and 0.9")
    btc_candles = candles_by_market["KRW-BTC"]
    output = {
        "train_fraction": float(train_fraction),
        "split_method": "chronological per-market 70/30; signals use only current and prior completed candles",
        "thresholds": {},
    }
    for threshold in btc_thresholds:
        market_results = {}
        train_returns = []
        test_returns = []
        for market, candles in sorted(candles_by_market.items()):
            if len(candles) < TURNOVER_LOOKBACK + 20:
                raise ValueError(f"not enough candles for walk-forward: {market}")
            split = int(len(candles) * float(train_fraction))
            if split <= TURNOVER_LOOKBACK or len(candles) - split < 20:
                raise ValueError(f"invalid walk-forward split for {market}")
            signals, details = build_signals(
                candles, btc_candles=btc_candles,
                min_btc_change_pct=float(threshold)
            )
            segments = {}
            for label, start, end in (
                ("train", 0, split),
                ("test", split, len(candles)),
            ):
                segment = candles[start:end]
                segment_signals = signals[start:end]
                ohlc = [
                    {key: row[key] for key in ("open", "high", "low", "close")}
                    for row in segment
                ]
                replay = run_backtest(
                    ohlc, segment_signals, starting_cash=1_000_000.0,
                    position_fraction=0.20, stop_pct=0.02,
                    target1_pct=0.03, target_pct=0.06,
                    target1_fraction=0.5, fee_rate=FEE_RATE,
                    slippage_rate=SLIPPAGE_RATE,
                )
                benchmark = calculate_buy_and_hold_benchmark(
                    segment, 1_000_000.0, FEE_RATE, SLIPPAGE_RATE
                )
                segments[label] = {
                    "return_pct": replay["return_pct"],
                    "buy_and_hold_return_pct": benchmark["return_pct"],
                    "signal_count": sum(segment_signals),
                    "closed_trade_count": replay["closed_trade_count"],
                    "win_rate_pct": replay["win_rate_pct"],
                    "profit_factor": replay["profit_factor"],
                    "max_drawdown_pct": replay["max_drawdown_pct"],
                    "first_candle": segment[0]["timestamp"],
                    "last_candle": segment[-1]["timestamp"],
                }
            train_returns.append(segments["train"]["return_pct"])
            test_returns.append(segments["test"]["return_pct"])
            market_results[market] = segments
        output["thresholds"][str(float(threshold))] = {
            "average_train_return_pct": sum(train_returns) / len(train_returns),
            "average_test_return_pct": sum(test_returns) / len(test_returns),
            "markets": market_results,
        }

    # Conservative research-only acceptance gate. A threshold is not promoted
    # merely because it is the least-bad candidate in a losing sample.
    for threshold_key, item in output["thresholds"].items():
        test_markets = [market["test"] for market in item["markets"].values()]
        enough_trades = all(market["closed_trade_count"] >= 30 for market in test_markets)
        positive_test_return = item["average_test_return_pct"] > 0
        profitable_each_market = all(
            market["profit_factor"] is not None and market["profit_factor"] >= 1.0
            for market in test_markets
        )
        item["research_gate"] = {
            "passed": bool(enough_trades and positive_test_return and profitable_each_market),
            "minimum_test_trades_per_market": 30,
            "enough_test_trades": enough_trades,
            "positive_average_test_return": positive_test_return,
            "profit_factor_at_least_one_each_market": profitable_each_market,
            "decision": "ELIGIBLE_FOR_FURTHER_PAPER_TESTING" if (
                enough_trades and positive_test_return and profitable_each_market
            ) else "REJECT_INSUFFICIENT_OR_UNPROFITABLE_EVIDENCE",
        }
    output["research_gate_policy"] = (
        "Research-only: each market needs >=30 closed out-of-sample trades, "
        "positive average test return, and profit factor >=1.0 in every market. "
        "Passing permits more paper testing only; it never unlocks live orders."
    )
    return output



def run_trend_filter_walk_forward(candles_by_market, configurations, train_fraction=0.70):
    """Evaluate predeclared 1h/4h momentum filters only on the later chronological segment."""
    if "KRW-BTC" not in candles_by_market:
        raise ValueError("KRW-BTC candles are required for trend-filter walk-forward")
    if not 0.5 <= float(train_fraction) <= 0.9:
        raise ValueError("train_fraction must be between 0.5 and 0.9")
    output = {"train_fraction": float(train_fraction), "configurations": {}}
    btc_candles = candles_by_market["KRW-BTC"]
    for config in configurations:
        label = str(config["name"])
        market_results = {}
        returns = []
        for market, candles in sorted(candles_by_market.items()):
            if len(candles) < TURNOVER_LOOKBACK + 20:
                raise ValueError(f"not enough candles for trend walk-forward: {market}")
            split = int(len(candles) * float(train_fraction))
            signals, _ = build_signals(
                candles,
                min_1h_change_pct=config.get("min_1h_change_pct"),
                min_4h_change_pct=config.get("min_4h_change_pct"),
            )
            segment = candles[split:]
            segment_signals = signals[split:]
            ohlc = [{key: row[key] for key in ("open", "high", "low", "close")} for row in segment]
            replay = run_backtest(
                ohlc, segment_signals, starting_cash=1_000_000.0,
                position_fraction=0.20, stop_pct=0.02,
                target1_pct=0.03, target_pct=0.06,
                target1_fraction=0.5, fee_rate=FEE_RATE,
                slippage_rate=SLIPPAGE_RATE,
            )
            market_results[market] = {
                "return_pct": replay["return_pct"],
                "closed_trade_count": replay["closed_trade_count"],
                "win_rate_pct": replay["win_rate_pct"],
                "profit_factor": replay["profit_factor"],
                "max_drawdown_pct": replay["max_drawdown_pct"],
                "signal_count": sum(segment_signals),
                "first_candle": segment[0]["timestamp"],
                "last_candle": segment[-1]["timestamp"],
            }
            returns.append(replay["return_pct"])
        enough = all(item["closed_trade_count"] >= 30 for item in market_results.values())
        positive = sum(returns) / len(returns) > 0
        pf_ok = all(item["profit_factor"] is not None and item["profit_factor"] >= 1.0 for item in market_results.values())
        output["configurations"][label] = {
            "min_1h_change_pct": config.get("min_1h_change_pct"),
            "min_4h_change_pct": config.get("min_4h_change_pct"),
            "average_test_return_pct": sum(returns) / len(returns),
            "markets": market_results,
            "research_gate": {
                "passed": bool(enough and positive and pf_ok),
                "enough_test_trades": enough,
                "positive_average_test_return": positive,
                "profit_factor_at_least_one_each_market": pf_ok,
                "decision": "ELIGIBLE_FOR_FURTHER_PAPER_TESTING" if enough and positive and pf_ok else "REJECT_INSUFFICIENT_OR_UNPROFITABLE_EVIDENCE",
            },
        }
    output["research_gate_policy"] = "Each market requires >=30 later-segment closed trades, positive average later-segment return, and PF >=1.0 in every market. Passing only permits more paper testing."
    return output


def format_multi_market_report(result):
    lines = [
        "【업비트 다종목 동일조건 백테스트 비교】",
        f"종목 수: {result['market_count']}개",
        f"종목별 초기자금: {result['starting_cash_per_market']:,.0f}원",
        f"동일가중 평균 전략 수익률: {result['equal_weight_average_return_pct']:+.2f}%",
        f"동일가중 평균 단순보유 수익률: {result['equal_weight_average_buy_and_hold_return_pct']:+.2f}%",
        f"평균 초과수익률: {result['equal_weight_average_excess_return_pct']:+.2f}%p",
        "",
    ]
    for market, item in result["markets"].items():
        factor = "산출 불가" if item["profit_factor"] is None else f"{item['profit_factor']:.2f}"
        lines.extend([
            f"[{market}] {item['first_candle']} ~ {item['last_candle']}",
            f"봉 {item['candle_count']:,}개 · 신호 {item['signal_count']}회 · 완료 거래 {item['closed_trade_count']}회",
            f"전략 {item['return_pct']:+.2f}% · 단순보유 {item['benchmark_buy_and_hold']['return_pct']:+.2f}% · 초과 {item['excess_return_vs_buy_and_hold_pct']:+.2f}%p",
            f"승률 {item['win_rate_pct']:.1f}% · 수익팩터 {factor} · MDD {item['max_drawdown_pct']:.2f}%",
            f"미청산 포지션: {'있음' if item['open_position'] else '없음'}",
            "",
        ])
    lines.extend([
        "【해석 주의】",
        "- 종목별 독립 가상계정 결과이며 자금을 공유하는 동시 포트폴리오 백테스트가 아닙니다.",
        "- 동일가중 평균은 종목별 수익률의 산술평균이며, 실제 계좌 수익률이 아닙니다.",
        "- 시장 국면 필터, 호가 스프레드, AI 판단, 다종목 간 자금경쟁은 반영하지 않습니다.",
        "- 과거 결과는 미래 수익을 보장하지 않으며 실전 주문은 실행하지 않습니다.",
    ])
    return "\n".join(lines)

def format_report(market, result):
    factor = result["profit_factor"]
    factor_text = "산출 불가" if factor is None else f"{factor:.2f}"
    return "\n".join([
        "【업비트 과거 데이터 단일 종목 백테스트】",
        f"종목: {market}",
        f"기간: {result['first_candle']} ~ {result['last_candle']}",
        f"완성 5분봉: {result['candle_count']:,}개",
        f"신호: {result['signal_count']}회 · 완료 포지션: {result['closed_trade_count']}회",
        f"초기자산: {result['starting_cash']:,.0f}원",
        f"최종평가액: {result['final_equity']:,.0f}원",
        f"순손익: {result['net_pnl']:+,.0f}원 ({result['return_pct']:+.2f}%)",
        f"승률: {result['win_rate_pct']:.1f}% · 수익팩터: {factor_text}",
        f"최대낙폭(MDD): {result['max_drawdown_pct']:.2f}%",
        f"단순 보유 수익률(전액 투자·비용 반영): {result['benchmark_buy_and_hold']['return_pct']:+.2f}%",
        f"전략 초과수익률: {result['excess_return_vs_buy_and_hold_pct']:+.2f}%p",
        f"미청산 포지션: {'있음' if result['open_position'] else '없음'}",
        "",
        "【검증 한계】",
        *[f"- {item}" for item in result["assumptions"]],
        "- 이 결과만으로 실전 수익성을 입증하지 않으며, 실전 주문은 실행하지 않습니다.",
    ])


def main():
    parser = argparse.ArgumentParser(description="Upbit 5-minute historical paper backtest")
    parser.add_argument("--market", default="", help="single KRW market; overrides --markets")
    parser.add_argument("--markets", default="KRW-BTC,KRW-ETH,KRW-XRP", help="comma-separated KRW markets for independent comparison")
    parser.add_argument("--candles", type=int, default=3000, help="number of recent completed 5m candles (max API page size 200)")
    parser.add_argument("--cash", type=float, default=1_000_000)
    parser.add_argument("--position-fraction", type=float, default=0.20)
    parser.add_argument("--json-out", default="", help="optional JSON report path")
    parser.add_argument("--momentum-sensitivity", action="store_true", help="compare market 24h momentum filters -2%, 0%, +1%, +2%")
    parser.add_argument("--btc-regime-sensitivity", action="store_true", help="compare BTC 24h regime filters -2%, 0%, +1%, +2%")
    parser.add_argument("--walk-forward", action="store_true", help="run chronological 70/30 out-of-sample BTC regime validation")
    parser.add_argument("--cost-sensitivity", action="store_true", help="compare baseline, 2x, and 3x fee/slippage assumptions")
    parser.add_argument("--trend-sensitivity", action="store_true", help="compare completed 1h/4h momentum filters with a chronological 70/30 later-segment test")
    args = parser.parse_args()

    markets = [args.market] if args.market else list(dict.fromkeys(
        value.strip().upper() for value in args.markets.split(",") if value.strip()
    ))
    if not markets:
        raise SystemExit("At least one KRW market is required")
    candles_by_market = {}
    for market in markets:
        rows = fetch_historical_candles(market, args.candles)
        if len(rows) <= TURNOVER_LOOKBACK + 1:
            raise SystemExit(
                f"Not enough completed candles for {market}: got {len(rows)}; need at least {TURNOVER_LOOKBACK + 2}"
            )
        candles_by_market[market] = rows
    if len(candles_by_market) == 1:
        market, candles = next(iter(candles_by_market.items()))
        result = run_historical_replay(candles, args.cash, args.position_fraction)
        result["candle_count"] = len(candles)
        print(format_report(market, result))
    else:
        result = run_multi_market_replay(candles_by_market, args.cash, args.position_fraction)
        print(format_multi_market_report(result))
    if len(candles_by_market) > 1:
        shared = run_shared_capital_multi_market_replay(
            candles_by_market, args.cash, args.position_fraction
        )
        result["shared_capital_portfolio"] = shared
        print("\\n【공유자금 통합 포트폴리오 시뮬레이션】")
        print(
            f"공통 5분봉 {shared['synchronized_candle_count']:,}개 · "
            f"진입 {shared['entry_count']}회 · 완료 거래 {shared['closed_trade_count']}회"
        )
        print(
            f"최종 평가액 {shared['final_equity']:,.0f}원 · "
            f"수익률 {shared['return_pct']:+.2f}% · "
            f"MDD {shared['max_drawdown_pct']:.2f}% · "
            f"동시 보유 {len(shared['open_positions'])}종목"
        )
    if len(candles_by_market) > 1:
        shared_trend = shared["shared_capital_trend_filter_walk_forward"]
        result["shared_capital_trend_filter_walk_forward"] = shared_trend
        print("\\n【공유자금 추세 필터 시간순 70/30 미래구간 검증】")
        print(
            f"검증 구간 {shared_trend['test_candle_count']:,}개 · "
            f"{shared_trend['test_first_candle']} ~ {shared_trend['test_last_candle']}"
        )
        for name, item in shared_trend["configurations"].items():
            factor = "산출 불가" if item["profit_factor"] is None else f"{item['profit_factor']:.2f}"
            print(
                f"{name}: 수익률 {item['return_pct']:+.2f}% · "
                f"MDD {item['max_drawdown_pct']:.2f}% · "
                f"거래 {item['closed_trade_count']}회 · "
                f"승/패 {item['wins']}/{item['losses']} · PF {factor} · "
                f"최종 평가액 {item['final_equity']:,.0f}원"
            )
        print("※ 동일 공유자금·동일 미래구간 비교이며 자동 전략선정 및 실전주문은 하지 않습니다.")

        repeated = run_repeated_shared_capital_walk_forward(
            candles_by_market, starting_cash=args.cash,
            position_fraction=args.position_fraction,
        )
        result["repeated_shared_capital_walk_forward"] = repeated
        print("\\n【반복형 공유자금 워크포워드 검증】")
        print(
            f"초기 학습 {repeated['initial_train_fraction']:.0%} · "
            f"미래 구간 {repeated['fold_count']}개 × {repeated['test_fraction']:.0%}"
        )
        for name, item in repeated["configurations"].items():
            gate = item["research_gate"]
            print(
                f"{name}: 구간 평균 {item['average_fold_return_pct']:+.2f}% · "
                f"최악 구간 {item['worst_fold_return_pct']:+.2f}% · "
                f"양수 구간 {item['positive_folds']}/{repeated['fold_count']} · "
                f"완료 거래 {item['total_closed_trade_count']}회 · "
                f"연구 게이트 {'통과' if gate['passed'] else '탈락'}"
            )
            for fold in item["folds"]:
                factor = "산출 불가" if fold["profit_factor"] is None else f"{fold['profit_factor']:.2f}"
                print(
                    f"  F{fold['fold']}: {fold['return_pct']:+.2f}% · "
                    f"MDD {fold['max_drawdown_pct']:.2f}% · "
                    f"거래 {fold['closed_trade_count']}회 · PF {factor}"
                )
        print("※ 반복 구간 모두 통과해도 추가 가상매매만 허용하며 실전 주문은 잠금 유지.")
    if args.momentum_sensitivity:
        sensitivity = {}
        for threshold in (-2.0, 0.0, 1.0, 2.0):
            comparison = run_multi_market_replay(
                candles_by_market, args.cash, args.position_fraction,
                min_change_pct=threshold
            )
            sensitivity[str(threshold)] = {
                "average_strategy_return_pct": comparison["equal_weight_average_return_pct"],
                "average_buy_and_hold_return_pct": comparison["equal_weight_average_buy_and_hold_return_pct"],
                "markets": {
                    market: {
                        "return_pct": item["return_pct"],
                        "signal_count": item["signal_count"],
                        "closed_trade_count": item["closed_trade_count"],
                        "win_rate_pct": item["win_rate_pct"],
                        "profit_factor": item["profit_factor"],
                        "max_drawdown_pct": item["max_drawdown_pct"],
                    }
                    for market, item in comparison["markets"].items()
                },
            }
        result["momentum_sensitivity"] = sensitivity
        print("\n【24시간 상승률 필터 민감도 분석】")
        for threshold, item in sensitivity.items():
            print(
                f"24h 변화율 >= {float(threshold):+.1f}% · "
                f"전략 평균 {item['average_strategy_return_pct']:+.2f}% · "
                f"단순보유 평균 {item['average_buy_and_hold_return_pct']:+.2f}%"
            )
    if args.btc_regime_sensitivity:
        if "KRW-BTC" not in candles_by_market:
            raise SystemExit("--btc-regime-sensitivity requires KRW-BTC in --markets")
        btc_sensitivity = {}
        for threshold in (-2.0, 0.0, 1.0, 2.0):
            comparison = run_multi_market_replay(
                candles_by_market, args.cash, args.position_fraction,
                min_btc_change_pct=threshold
            )
            btc_sensitivity[str(threshold)] = {
                "average_strategy_return_pct": comparison["equal_weight_average_return_pct"],
                "average_buy_and_hold_return_pct": comparison["equal_weight_average_buy_and_hold_return_pct"],
                "markets": {
                    market: {
                        "return_pct": item["return_pct"],
                        "signal_count": item["signal_count"],
                        "closed_trade_count": item["closed_trade_count"],
                        "win_rate_pct": item["win_rate_pct"],
                        "profit_factor": item["profit_factor"],
                        "max_drawdown_pct": item["max_drawdown_pct"],
                    }
                    for market, item in comparison["markets"].items()
                },
            }
        result["btc_regime_sensitivity"] = btc_sensitivity
        print("\n【BTC 24시간 추세 필터 민감도 분석】")
        for threshold, item in btc_sensitivity.items():
            print(
                f"BTC 24h 변화율 >= {float(threshold):+.1f}% · "
                f"전략 평균 {item['average_strategy_return_pct']:+.2f}% · "
                f"단순보유 평균 {item['average_buy_and_hold_return_pct']:+.2f}%"
            )
    if args.trend_sensitivity:
        configurations = [
            {"name": "baseline", "min_1h_change_pct": None, "min_4h_change_pct": None},
            {"name": "1h_nonnegative", "min_1h_change_pct": 0.0, "min_4h_change_pct": None},
            {"name": "4h_nonnegative", "min_1h_change_pct": None, "min_4h_change_pct": 0.0},
            {"name": "1h_0p2_4h_0p5", "min_1h_change_pct": 0.2, "min_4h_change_pct": 0.5},
            {"name": "1h_0p5_4h_1p0", "min_1h_change_pct": 0.5, "min_4h_change_pct": 1.0},
        ]
        trend_results = {}
        for config in configurations:
            comparison = run_multi_market_replay(
                candles_by_market, args.cash, args.position_fraction,
                min_1h_change_pct=config["min_1h_change_pct"],
                min_4h_change_pct=config["min_4h_change_pct"],
            )
            trend_results[config["name"]] = {
                "min_1h_change_pct": config["min_1h_change_pct"],
                "min_4h_change_pct": config["min_4h_change_pct"],
                "average_strategy_return_pct": comparison["equal_weight_average_return_pct"],
                "markets": {
                    market: {
                        "return_pct": item["return_pct"],
                        "closed_trade_count": item["closed_trade_count"],
                        "win_rate_pct": item["win_rate_pct"],
                        "profit_factor": item["profit_factor"],
                        "max_drawdown_pct": item["max_drawdown_pct"],
                    } for market, item in comparison["markets"].items()
                },
            }
        oos = run_trend_filter_walk_forward(candles_by_market, configurations)
        result["trend_sensitivity"] = trend_results
        result["trend_filter_walk_forward"] = oos
        print("\\n【1시간/4시간 추세 필터 민감도 및 미래구간 검증】")
        for name, item in trend_results.items():
            gate = oos["configurations"][name]["research_gate"]
            print(f"{name}: 전체 평균 {item['average_strategy_return_pct']:+.2f}% · 미래구간 {oos['configurations'][name]['average_test_return_pct']:+.2f}% · 연구 게이트 {'통과' if gate['passed'] else '탈락'}")
            for market, metrics in item["markets"].items():
                factor = "산출 불가" if metrics["profit_factor"] is None else f"{metrics['profit_factor']:.2f}"
                print(f"  {market}: {metrics['return_pct']:+.2f}% · 거래 {metrics['closed_trade_count']}회 · PF {factor} · MDD {metrics['max_drawdown_pct']:.2f}%")
    if args.cost_sensitivity:
        cost_scenarios = [
            ("baseline", FEE_RATE, SLIPPAGE_RATE),
            ("2x_cost", FEE_RATE * 2, SLIPPAGE_RATE * 2),
            ("3x_cost", FEE_RATE * 3, SLIPPAGE_RATE * 3),
        ]
        cost_results = {}
        for label, fee, slippage in cost_scenarios:
            comparison = run_multi_market_replay(
                candles_by_market, args.cash, args.position_fraction,
                fee_rate=fee, slippage_rate=slippage
            )
            cost_results[label] = {
                "fee_rate": fee,
                "slippage_rate": slippage,
                "average_strategy_return_pct": comparison["equal_weight_average_return_pct"],
                "average_buy_and_hold_return_pct": comparison["equal_weight_average_buy_and_hold_return_pct"],
                "markets": {
                    market: {
                        "return_pct": item["return_pct"],
                        "closed_trade_count": item["closed_trade_count"],
                        "win_rate_pct": item["win_rate_pct"],
                        "profit_factor": item["profit_factor"],
                        "max_drawdown_pct": item["max_drawdown_pct"],
                    }
                    for market, item in comparison["markets"].items()
                },
            }
        result["cost_sensitivity"] = cost_results
        print("\\n【거래비용 스트레스 테스트】")
        for label, item in cost_results.items():
            print(
                f"{label}: 수수료 {item['fee_rate'] * 100:.3f}% · "
                f"슬리피지 {item['slippage_rate'] * 100:.3f}% · "
                f"전략 평균 {item['average_strategy_return_pct']:+.2f}% · "
                f"단순보유 평균 {item['average_buy_and_hold_return_pct']:+.2f}%"
            )
            for market, metrics in item["markets"].items():
                factor = "산출 불가" if metrics["profit_factor"] is None else f"{metrics['profit_factor']:.2f}"
                print(
                    f"  {market}: {metrics['return_pct']:+.2f}% · "
                    f"거래 {metrics['closed_trade_count']}회 · PF {factor} · "
                    f"MDD {metrics['max_drawdown_pct']:.2f}%"
                )
    if args.walk_forward:
        walk_forward = run_walk_forward_replay(candles_by_market)
        result["walk_forward"] = walk_forward
        print("\n【시간순 70/30 워크포워드 검증】")
        for threshold, item in walk_forward["thresholds"].items():
            gate = item["research_gate"]
            print(
                f"BTC 24h >= {float(threshold):+.1f}% · "
                f"학습구간 평균 {item['average_train_return_pct']:+.2f}% · "
                f"미래검증 구간 평균 {item['average_test_return_pct']:+.2f}%"
            )
            print(
                f"  연구 게이트: {'통과' if gate['passed'] else '탈락'} · "
                f"미래 거래수 기준 {'충족' if gate['enough_test_trades'] else '미충족'} · "
                f"미래 평균수익 {'양수' if gate['positive_average_test_return'] else '음수/0'} · "
                f"전 종목 PF>=1 {'충족' if gate['profit_factor_at_least_one_each_market'] else '미충족'}"
            )
            for market, segments in item["markets"].items():
                test = segments["test"]
                factor = "산출 불가" if test["profit_factor"] is None else f"{test['profit_factor']:.2f}"
                print(
                    f"    {market}: 미래수익 {test['return_pct']:+.2f}% · "
                    f"거래 {test['closed_trade_count']}회 · 승률 {test['win_rate_pct']:.1f}% · "
                    f"PF {factor} · MDD {test['max_drawdown_pct']:.2f}%"
                )
        print("연구 게이트 기준: 종목별 미래검증 거래 30회 이상, 평균 미래수익 양수, 모든 종목 PF 1.0 이상.")
        print("게이트 통과는 추가 가상매매 검토만 허용하며 실전 주문 잠금과 무관합니다.")
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"JSON_REPORT_SAVED: {args.json_out}")


if __name__ == "__main__":
    main()
