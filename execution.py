"""Execution adapters. PAPER is available; LIVE is hard-locked."""
import math

LIVE_LOCKED = True


def _positive_finite(value, label):
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite positive number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{label} must be a finite positive number")
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{label} must be a finite positive number")
    return number


class PaperBroker:
    def __init__(self, fee_rate=0.0005, slippage_rate=0.001):
        self.fee_rate = self._rate(fee_rate, "fee_rate")
        self.slippage_rate = self._rate(slippage_rate, "slippage_rate")

    @staticmethod
    def _rate(value, label):
        if isinstance(value, bool):
            raise ValueError(f"{label} must be finite and in [0, 1)")
        try:
            rate = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"{label} must be finite and in [0, 1)")
        if not math.isfinite(rate) or not 0 <= rate < 1:
            raise ValueError(f"{label} must be finite and in [0, 1)")
        return rate

    def buy(self, market, price, krw):
        price = _positive_finite(price, "price")
        krw = _positive_finite(krw, "krw")
        fill = price * (1 + self.slippage_rate)
        fee = krw * self.fee_rate
        quantity = (krw - fee) / fill
        if not all(math.isfinite(x) and x > 0 for x in (fill, quantity)):
            raise ValueError("buy calculation produced an invalid fill")
        return {"mode":"PAPER", "side":"BUY", "market":market,
                "requested_price":price, "fill_price":fill,
                "quantity":quantity, "fee":fee, "spent":krw}

    def sell(self, market, price, quantity):
        price = _positive_finite(price, "price")
        quantity = _positive_finite(quantity, "quantity")
        fill = price * (1 - self.slippage_rate)
        gross = fill * quantity
        fee = gross * self.fee_rate
        received = gross - fee
        if not all(math.isfinite(x) and x > 0 for x in (fill, gross, received)):
            raise ValueError("sell calculation produced an invalid fill")
        return {"mode":"PAPER", "side":"SELL", "market":market,
                "requested_price":price, "fill_price":fill,
                "quantity":quantity, "fee":fee, "received":received}


class UpbitLiveBroker:
    """Intentionally non-operational until separately reviewed and authorized."""
    def __init__(self, *args, **kwargs):
        raise RuntimeError("실전 주문 잠금 상태입니다. LIVE 주문은 실행되지 않습니다.")
    def buy(self, *args, **kwargs):
        raise RuntimeError("LIVE_LOCKED: 실제 주문 차단")
    def sell(self, *args, **kwargs):
        raise RuntimeError("LIVE_LOCKED: 실제 주문 차단")


def execution_mode():
    # Environment variables cannot unlock live trading.
    return "PAPER"
