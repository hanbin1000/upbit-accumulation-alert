"""Execution adapters. PAPER is available; LIVE is hard-locked."""
import os

LIVE_LOCKED = True

class PaperBroker:
    def __init__(self, fee_rate=0.0005, slippage_rate=0.001):
        self.fee_rate = fee_rate
        self.slippage_rate = slippage_rate

    def buy(self, market, price, krw):
        fill = price * (1 + self.slippage_rate)
        fee = krw * self.fee_rate
        quantity = max(0.0, (krw - fee) / fill)
        return {"mode":"PAPER", "side":"BUY", "market":market,
                "requested_price":price, "fill_price":fill,
                "quantity":quantity, "fee":fee, "spent":krw}

    def sell(self, market, price, quantity):
        fill = price * (1 - self.slippage_rate)
        gross = fill * quantity
        fee = gross * self.fee_rate
        return {"mode":"PAPER", "side":"SELL", "market":market,
                "requested_price":price, "fill_price":fill,
                "quantity":quantity, "fee":fee, "received":gross-fee}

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
