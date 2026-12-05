"""Execution model: the rules that decide whether a pre-market order could actually have filled.

The backtest ships with `BUY_OPEN_PRICE=true`, which books every buy at the session's open no
matter what price the order asked for. Measured on the 2026 dd20 run, **198 of 431 fills (46 %)**
printed above the limit price the order itself carried — a real pre-market limit would not have
filled on those, and a limit-up open has no sellers at all.

`resolve_buy_fill` is the pure decision function so it can be tested without the engine:

    open <= limit                      fill at the open      (you got a better price than you asked)
    open >  limit, low <= limit        fill at the limit     (the dip came to you)
    open >  limit, low >  limit        no fill               (the gap never came back)

`limit` itself is `target + (open - target) * ratio`: ratio 0 is the strict reading (never pay more
than you asked — the shipped BALANCE_PRICE_RATIO is 0.0), ratio 1 would chase the open.
"""
from __future__ import annotations


def resolve_buy_fill(open_price: float, high_price: float, low_price: float,
                     target_price: float, ratio: float = 0.0,
                     force_open: bool = False) -> tuple[bool, float, str]:
    """Return (filled, fill_price, reason)."""
    if force_open:
        return True, open_price, 'forced open fill (BUY_OPEN_PRICE=true)'

    if target_price <= 0:
        return True, open_price, 'no limit price on the order'

    if open_price <= target_price:
        return True, open_price, f'open {open_price:.3f} <= limit {target_price:.3f}'

    limit_price = target_price + (open_price - target_price) * max(0.0, min(1.0, ratio))
    if low_price <= limit_price:
        return True, limit_price, f'opened {open_price:.3f} above limit, low {low_price:.3f} reached {limit_price:.3f}'
    return False, 0.0, f'gapped open {open_price:.3f} above limit {limit_price:.3f}, low {low_price:.3f} never came back'


def buy_cost(amount: float, commission_rate: float, slippage_pct: float = 0.0,
             min_commission: float = 5.0) -> dict:
    """Cost of a buy that actually printed at `amount` worth of shares.

    Slippage is charged on top of the fill: the price you get is worse than the price you saw.
    """
    slipped = amount * (1.0 + slippage_pct)
    commission = max(slipped * commission_rate, min_commission)
    return {'gross': slipped, 'commission': commission, 'total': slipped + commission,
            'slippage': slipped - amount}
