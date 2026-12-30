"""Independent shadow portfolios for apples-to-apples paper strategy comparison."""
from datetime import datetime, timezone


MIN_COMPARISON_LIFECYCLES = 30


def _new_account(starting_cash):
    return {
        "cash": float(starting_cash),
        "starting_cash": float(starting_cash),
        "positions": {},
        "closed_trades": [],
        "equity_snapshots": [{"timestamp": "initial", "equity": float(starting_cash)}],
        "peak_equity": float(starting_cash),
        "max_drawdown_pct": 0.0,
        "entries_opened": 0,
        "entries_skipped": 0,
        "seeded_primary_trade_ids": [],
    }


def create_shadow_accounts(starting_cash=1_000_000):
    """Create separate dynamic-budget and fixed-budget paper accounts."""
    return {
        "dynamic": _new_account(starting_cash),
        "fixed": _new_account(starting_cash),
    }


def ensure_shadow_accounts(state, starting_cash=1_000_000):
    accounts = state.setdefault("shadow_accounts", create_shadow_accounts(starting_cash))
    if not isinstance(accounts, dict) or not all(
        isinstance(accounts.get(name), dict) for name in ("dynamic", "fixed")
    ):
        raise ValueError("shadow_accounts 형식 오류: 기존 기록 보호를 위해 실행 중단")
    for name in ("dynamic", "fixed"):
        account = accounts[name]
        for key, value in _new_account(starting_cash).items():
            account.setdefault(key, value)
        if not isinstance(account["positions"], dict) or not isinstance(account["closed_trades"], list):
            raise ValueError(f"shadow_accounts.{name} 형식 오류")
        if not isinstance(account["seeded_primary_trade_ids"], list):
            raise ValueError(f"shadow_accounts.{name}.seeded_primary_trade_ids 형식 오류")
        if not account["equity_snapshots"]:
            account["equity_snapshots"].append({
                "timestamp": "comparison-start",
                "equity": float(account["starting_cash"]),
            })
        snapshot_values = [
            float(row["equity"])
            for row in account["equity_snapshots"]
            if isinstance(row, dict) and "equity" in row
        ]
        observed_peak = max(snapshot_values, default=float(account["starting_cash"]))
        account.setdefault("peak_equity", observed_peak)
        if "max_drawdown_pct" not in account:
            running_peak = 0.0
            observed_mdd = 0.0
            for value in snapshot_values:
                running_peak = max(running_peak, value)
                if running_peak > 0:
                    observed_mdd = max(observed_mdd, (running_peak - value) / running_peak * 100)
            account["max_drawdown_pct"] = round(observed_mdd, 6)
    return accounts



def seed_shadow_accounts_from_primary(state, max_positions=5):
    """Start forward-only shadow comparisons from already-open primary positions.

    Existing primary holdings predate the shadow portfolios. Copy their current
    book state into both shadow accounts once, using the same remaining cost basis.
    This creates a fair forward-looking baseline; it does not fabricate past
    shadow fills or claim different historical sizing.
    """
    accounts = ensure_shadow_accounts(state)
    primary_positions = state.get("positions", {})
    if not isinstance(primary_positions, dict):
        raise ValueError("primary positions 형식 오류")

    seeded = []
    for market, source in primary_positions.items():
        trade_id = source.get("trade_id")
        seed_id = str(trade_id) if trade_id else "{}|{}".format(
            market, source.get("opened_at") or source.get("entry", "")
        )
        for name in ("dynamic", "fixed"):
            account = accounts[name]
            seeded_ids = account["seeded_primary_trade_ids"]
            if seed_id in seeded_ids:
                continue
            existing = account["positions"].get(market)
            if existing is not None:
                # Migrate positions seeded before seed IDs were persisted.
                if existing.get("trade_id") == trade_id:
                    seeded_ids.append(seed_id)
                continue
            if len(account["positions"]) >= max_positions:
                account["entries_skipped"] += 1
                continue
            quantity = float(source.get("quantity", 0))
            cost = float(source.get("cost_remaining", source.get("initial_budget", 0)))
            entry_fee = float(source.get("entry_fee", 0))
            if quantity <= 0 or cost <= 0 or entry_fee < 0 or cost + entry_fee > account["cash"]:
                account["entries_skipped"] += 1
                continue
            copied = {
                key: source[key]
                for key in (
                    "entry", "quantity", "entry_fee", "stop", "target1", "target2",
                    "target1_done", "opened_at", "trade_id", "risk_multiplier",
                )
                if key in source
            }
            copied["quantity"] = quantity
            copied["cost_remaining"] = cost
            copied.setdefault("entry", float(source.get("entry", 0)))
            copied.setdefault("stop", copied["entry"] * 0.98)
            copied.setdefault("target1", copied["entry"] * 1.03)
            copied.setdefault("target2", copied["entry"] * 1.06)
            copied.setdefault("target1_done", False)
            copied["legacy_seeded"] = True
            account["positions"][market] = copied
            # The primary account's cost_remaining is the full cash budget:
            # PaperBroker.buy already deducted the entry fee from that budget.
            # Subtracting entry_fee again would double-count it.
            account["cash"] -= cost
            seeded_ids.append(seed_id)
            seeded.append((name, market, cost, entry_fee))
    return seeded

def mirror_shadow_entries(state, opened, broker, max_positions=5):
    """Mirror only entries accepted by the primary signal/risk pipeline.

    Both portfolios receive the same approved entry signals and quotes. Their
    cash, sizing, holdings, and exits are tracked independently. This isolates
    sizing effects but does not simulate signals the primary account skipped.
    """
    accounts = ensure_shadow_accounts(state)
    mirrored = []
    for market, source in opened:
        budgets = {
            "dynamic": float(source.get("initial_budget", source.get("cost_remaining", 0))),
            "fixed": float(source.get("base_budget", source.get("initial_budget", 0))),
        }
        for name, budget in budgets.items():
            account = accounts[name]
            if market in account["positions"] or len(account["positions"]) >= max_positions:
                account["entries_skipped"] += 1
                continue
            budget = min(budget, account["cash"])
            budget = int(budget // 1000) * 1000
            if budget < 5000:
                account["entries_skipped"] += 1
                continue
            quote = float(source.get("requested_entry", source["entry"]))
            fill = broker.buy(market, quote, budget)
            entry = fill["fill_price"]
            account["positions"][market] = {
                "entry": entry,
                "quantity": fill["quantity"],
                "cost_remaining": budget,
                "stop": entry * 0.98,
                "target1": entry * 1.03,
                "target2": entry * 1.06,
                "target1_done": False,
                "opened_at": source.get("opened_at"),
                "trade_id": source.get("trade_id"),
                "risk_multiplier": source.get("risk_multiplier"),
            }
            account["cash"] -= budget
            account["entries_opened"] += 1
            mirrored.append((name, market, budget))
    return mirrored


def _close_leg(account, market, position, price, broker, reason, quantity=None):
    quantity = position["quantity"] if quantity is None else min(quantity, position["quantity"])
    fraction = quantity / position["quantity"] if position["quantity"] else 0.0
    fill = broker.sell(market, price, quantity)
    cost = position["cost_remaining"] * fraction
    pnl = fill["received"] - cost
    account["cash"] += fill["received"]
    account["closed_trades"].append({
        "market": market,
        "trade_id": position.get("trade_id"),
        "opened_at": position.get("opened_at"),
        "closed_at": datetime.now(timezone.utc).isoformat(),
        "pnl": round(pnl, 2),
        "reason": reason,
    })
    position["quantity"] -= quantity
    position["cost_remaining"] -= cost
    return pnl


def manage_shadow_accounts(state, ticker_by_market, broker):
    accounts = ensure_shadow_accounts(state)
    alerts = []
    for name, account in accounts.items():
        for market in list(account["positions"]):
            position = account["positions"][market]
            ticker = ticker_by_market.get(market)
            if not ticker:
                continue
            price = float(ticker["trade_price"])
            if price <= position["stop"]:
                _close_leg(account, market, position, price, broker, "손절")
                del account["positions"][market]
                alerts.append((name, market, "손절"))
                continue
            if not position["target1_done"] and price >= position["target1"]:
                _close_leg(account, market, position, price, broker, "1차 목표 부분매도",
                           position["quantity"] * 0.5)
                position["target1_done"] = True
            if market in account["positions"] and price >= position["target2"]:
                _close_leg(account, market, position, price, broker, "2차 목표")
                del account["positions"][market]
                alerts.append((name, market, "2차 목표"))
    return alerts


def _account_mark(account, ticker_by_market, broker):
    position_value = 0.0
    unrealized = 0.0
    unpriced_markets = []
    for market, position in account["positions"].items():
        ticker = ticker_by_market.get(market)
        try:
            price = float(ticker["trade_price"]) if isinstance(ticker, dict) else 0.0
        except (KeyError, TypeError, ValueError, OverflowError):
            price = 0.0

        # Missing, malformed, non-finite, or non-positive quotes must not be
        # replaced with the entry price. Keep book cost in equity and expose
        # the stale holding so reports cannot mistake it for a fresh mark.
        import math
        if not math.isfinite(price) or price <= 0:
            book_cost = float(position["cost_remaining"])
            position_value += book_cost
            unpriced_markets.append(market)
            continue

        liquidation = broker.sell(market, price, position["quantity"])["received"]
        position_value += liquidation
        unrealized += liquidation - float(position["cost_remaining"])
    equity = float(account["cash"]) + position_value
    return {
        "equity": equity,
        "position_value": position_value,
        "unrealized_pnl": unrealized,
        "unpriced_markets": unpriced_markets,
    }


def record_shadow_snapshots(state, ticker_by_market, broker):
    accounts = ensure_shadow_accounts(state)
    now = datetime.now(timezone.utc).isoformat()
    for account in accounts.values():
        mark = _account_mark(account, ticker_by_market, broker)
        equity = round(mark["equity"], 2)
        peak = max(float(account.get("peak_equity", 0.0) or 0.0), equity)
        prior_mdd = float(account.get("max_drawdown_pct", 0.0) or 0.0)
        drawdown = (peak - equity) / peak * 100 if peak > 0 else 0.0
        account["peak_equity"] = round(peak, 2)
        account["max_drawdown_pct"] = round(max(prior_mdd, drawdown), 6)
        account["equity_snapshots"].append({"timestamp": now, "equity": equity})
        account["equity_snapshots"] = account["equity_snapshots"][-2000:]


def _lifecycle_key(record, fallback_index=0):
    trade_id = record.get("trade_id")
    if trade_id:
        return str(trade_id)
    market = record.get("market", "unknown")
    opened_at = record.get("opened_at") or f"legacy-index-{fallback_index}"
    return f"legacy:{market}:{opened_at}"


def shadow_account_summary(state, ticker_by_market, broker):
    accounts = ensure_shadow_accounts(state)
    summary = {}
    for name, account in accounts.items():
        open_lifecycle_keys = {
            _lifecycle_key({**position, "market": market})
            for market, position in account["positions"].items()
        }
        lifecycles = {}
        for index, trade in enumerate(account["closed_trades"]):
            key = _lifecycle_key(trade, index)
            lifecycles.setdefault(key, 0.0)
            lifecycles[key] += float(trade.get("pnl", 0))
        # Partial exits do not count toward the sample threshold until the
        # remaining position is fully closed.
        completed_lifecycles = {
            key: pnl for key, pnl in lifecycles.items()
            if key not in open_lifecycle_keys
        }
        mark = _account_mark(account, ticker_by_market, broker)
        peak = float(account.get("peak_equity", 0.0) or 0.0)
        mdd = float(account.get("max_drawdown_pct", 0.0) or 0.0)
        for snap in account["equity_snapshots"]:
            equity = float(snap["equity"])
            peak = max(peak, equity)
            if peak > 0:
                mdd = max(mdd, (peak - equity) / peak * 100)
        if peak > 0:
            mdd = max(mdd, (peak - mark["equity"]) / peak * 100)
        realized = sum(lifecycles.values())
        lifecycle_pnls = list(completed_lifecycles.values())
        winning_pnls = [pnl for pnl in lifecycle_pnls if pnl > 0]
        losing_pnls = [pnl for pnl in lifecycle_pnls if pnl < 0]
        gross_profit = sum(winning_pnls)
        gross_loss = abs(sum(losing_pnls))
        profit_factor = gross_profit / gross_loss if gross_loss else (None if not gross_profit else 0.0)
        summary[name] = {
            "cash": float(account["cash"]),
            "equity": mark["equity"],
            "unrealized_pnl": mark["unrealized_pnl"],
            "unpriced_markets": list(mark["unpriced_markets"]),
            "realized_pnl": realized,
            "closed_lifecycles": len(completed_lifecycles),
            "wins": len(winning_pnls),
            "losses": len(losing_pnls),
            "win_rate_pct": (
                len(winning_pnls) / len(completed_lifecycles) * 100 if completed_lifecycles else 0.0
            ),
            "gross_profit": gross_profit,
            "gross_loss": gross_loss,
            "average_win": gross_profit / len(winning_pnls) if winning_pnls else 0.0,
            "average_loss": gross_loss / len(losing_pnls) if losing_pnls else 0.0,
            "profit_factor": profit_factor,
            "return_pct": (
                (mark["equity"] / account["starting_cash"] - 1) * 100
                if account["starting_cash"] else 0.0
            ),
            "max_drawdown_pct": mdd,
            "entries_opened": account["entries_opened"],
            "entries_skipped": account["entries_skipped"],
            "open_positions": len(account["positions"]),
            "sample_minimum": MIN_COMPARISON_LIFECYCLES,
            "sample_remaining": max(0, MIN_COMPARISON_LIFECYCLES - len(completed_lifecycles)),
            "sample_status": (
                "최소 표본 충족" if len(completed_lifecycles) >= MIN_COMPARISON_LIFECYCLES
                else "표본 부족"
            ),
        }
    return summary


def format_shadow_comparison(state, ticker_by_market, broker):
    summary = shadow_account_summary(state, ticker_by_market, broker)
    dynamic = summary["dynamic"]
    fixed = summary["fixed"]
    return [
        "【독립 그림자 가상계좌 비교】",
        (
            "비교 판정: 최소 표본 충족 · 추가 검증 필요"
            if min(dynamic["closed_lifecycles"], fixed["closed_lifecycles"]) >= MIN_COMPARISON_LIFECYCLES
            else f"비교 판정: 보류 · 양쪽 계좌 각각 {MIN_COMPARISON_LIFECYCLES}회 청산 필요 "
                 f"(현재 동적 {dynamic['closed_lifecycles']}회 / 고정 {fixed['closed_lifecycles']}회)"
        ),
        f"동적 예산: 평가자산 {dynamic['equity']:,.0f}원 · 수익률 {dynamic['return_pct']:+.2f}% · 실현손익 {dynamic['realized_pnl']:+,.0f}원",
        f"고정 20만원: 평가자산 {fixed['equity']:,.0f}원 · 수익률 {fixed['return_pct']:+.2f}% · 실현손익 {fixed['realized_pnl']:+,.0f}원",
        f"포지션 승률(동적/고정): {dynamic['win_rate_pct']:.1f}% / {fixed['win_rate_pct']:.1f}%",
        f"수익 팩터(동적/고정): {dynamic['profit_factor'] if dynamic['profit_factor'] is not None else '표본 없음'} / {fixed['profit_factor'] if fixed['profit_factor'] is not None else '표본 없음'}",
        f"평균 이익/손실(동적): {dynamic['average_win']:+,.0f}원 / -{dynamic['average_loss']:,.0f}원",
        f"평균 이익/손실(고정): {fixed['average_win']:+,.0f}원 / -{fixed['average_loss']:,.0f}원",
        f"관측 MDD(동적/고정): {dynamic['max_drawdown_pct']:.2f}% / {fixed['max_drawdown_pct']:.2f}%",
        f"청산 완료 포지션(동적/고정): {dynamic['closed_lifecycles']}회 / {fixed['closed_lifecycles']}회",
        f"현재 보유 종목(동적/고정): {dynamic['open_positions']}개 / {fixed['open_positions']}개",
        (
            "시세 확인 불가(동적/고정): "
            f"{', '.join(dynamic['unpriced_markets']) or '없음'} / "
            f"{', '.join(fixed['unpriced_markets']) or '없음'}"
        ),
        f"공통 신호 진입 횟수(동적/고정): {dynamic['entries_opened']}회 / {fixed['entries_opened']}회",
        "※ 같은 승인 신호와 시세를 공유하지만 현금·진입 금액·청산·평가자산은 계좌별로 독립 계산합니다.",
        "※ 기본 계좌가 승인하지 않은 신호까지 별도로 탐색하는 완전 독립 전략 백테스트는 아닙니다.",
    ]
