"""Execution realism: the fill decision, plus the costs the shipped model was not charging.

Two separate lies lived in the backtest:

1. `BUY_OPEN_PRICE=true` books every buy at the session open, even when the order's own limit was
   lower. On the 2026 dd20 run 198/431 fills (46 %) printed above that limit; a real pre-market
   limit would have missed them, and a limit-up open has no sellers at all.
2. Commission was 0.00341 % (a placeholder) and there was no buy-side slippage, against a real
   ~0.025 % and 0.1-0.2 %.
"""
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from backtest.utils.exec_model import buy_cost, resolve_buy_fill  # noqa: E402


def test_opens_below_the_limit_fills_at_the_open():
    filled, price, _ = resolve_buy_fill(open_price=10.00, high_price=10.5, low_price=9.8,
                                        target_price=10.20)
    assert filled and price == 10.00


def test_gap_above_the_limit_waits_for_a_dip_and_fills_at_the_limit():
    filled, price, why = resolve_buy_fill(open_price=10.60, high_price=10.8, low_price=10.05,
                                          target_price=10.20)
    assert filled
    assert price == pytest.approx(10.20), why


def test_gap_above_the_limit_that_never_comes_back_does_not_fill():
    filled, price, why = resolve_buy_fill(open_price=10.60, high_price=10.9, low_price=10.40,
                                          target_price=10.20)
    assert not filled and price == 0.0
    assert 'never came back' in why


def test_force_open_reproduces_the_shipped_behaviour():
    filled, price, _ = resolve_buy_fill(open_price=10.60, high_price=10.9, low_price=10.40,
                                        target_price=10.20, force_open=True)
    assert filled and price == 10.60


def test_a_limit_up_open_cannot_be_bought_by_a_limit_order():
    """At the limit-up there are no sellers: even force_open is refused by the board guard, and
    without it the strict model still cannot fill above its own limit."""
    filled, _, _ = resolve_buy_fill(open_price=11.00, high_price=11.00, low_price=11.00,
                                    target_price=10.20)
    assert not filled


def test_buy_cost_charges_commission_and_slippage():
    c = buy_cost(100_000, commission_rate=0.00025, slippage_pct=0.0015)
    assert c['slippage'] == pytest.approx(150.0)
    assert c['gross'] == pytest.approx(100_150.0)
    assert c['commission'] == pytest.approx(100_150.0 * 0.00025)
    assert c['total'] == pytest.approx(c['gross'] + c['commission'])


def test_buy_cost_honours_the_five_yuan_minimum():
    c = buy_cost(1_000, commission_rate=0.00025, slippage_pct=0.0)
    assert c['commission'] == pytest.approx(5.0)


def _engine_env(extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ('COMMISSION_RATE', 'BUY_SLIPPAGE_PCT', 'SELL_SLIPPAGE_PCT',
                        'BUY_OPEN_PRICE', 'LIMIT_BOARD_GUARD')}
    env.update(extra)
    return env


def test_commission_rate_env_override_reaches_the_engine():
    code = ("import sys;sys.path.insert(0,%r);"
            "import backtest.engine as e;"
            "print(f'{e.COMMISSION:.8f}', f'{e.BUY_SLIPPAGE:.6f}', f'{e.SELL_SLIPPAGE:.6f}')" % ROOT)
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, cwd=ROOT,
                         env=_engine_env({'COMMISSION_RATE': '0.00025',
                                          'BUY_SLIPPAGE_PCT': '0.0015',
                                          'SELL_SLIPPAGE_PCT': '0.0015'}), timeout=240)
    assert out.returncode == 0, out.stderr[-800:]
    assert out.stdout.strip().splitlines()[-1] == '0.00025000 0.001500 0.001500'


def test_shipped_defaults_stay_reproducible_when_the_env_is_silent():
    code = ("import sys;sys.path.insert(0,%r);"
            "import backtest.engine as e;"
            "print(f'{e.COMMISSION:.8f}', f'{e.BUY_SLIPPAGE:.6f}', f'{e.SELL_SLIPPAGE:.6f}')" % ROOT)
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, cwd=ROOT,
                         env=_engine_env({}), timeout=240)
    assert out.returncode == 0, out.stderr[-800:]
    assert out.stdout.strip().splitlines()[-1] == '0.00003410 0.000000 0.000000'
