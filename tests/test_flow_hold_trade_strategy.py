"""ts_7AZ_96MA_flow_hold_trade: the hold book with the sizing/liquidity rules that make it executable.

The strategy adds no signal — selection and the 5-session clock come from ts_7AZ_96MA_flow_hold.
What is asserted here is the contract: it pins the four tradability knobs, it does not silently
change the exit contract, and it is registered everywhere the engine looks a strategy up.
"""
import ast
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
FILE = ROOT / 'backtest' / 'strategies' / 'ts_7AZ_96MA_flow_hold_trade.py'
SRC = FILE.read_text()
ENGINE = (ROOT / 'backtest' / 'engine.py').read_text()


def test_pins_the_tradability_knobs():
    for key, val in [('FLOW_SIZE_SLOTS', '4'), ('FLOW_MAX_POS_PCT', '0.25'),
                     ('FLOW_SKIP_REGIMES', 'bear'), ('FLOW_MIN_ADV', '5000000'),
                     ('FLOW_MAX_ADV_PCT', '0.05')]:
        assert f"os.environ.setdefault('{key}', '{val}')" in SRC, key


def test_pins_are_setdefault_so_an_ab_can_override_them():
    assert 'os.environ[' not in SRC.replace("sys.path.insert", '')


def test_does_not_reimplement_selection_or_exits():
    # it must delegate, not fork, or the two books would drift apart
    # the hold module's import is what applies the exit pins; run() comes from the review module
    assert 'import backtest.strategies.ts_7AZ_96MA_flow_hold' in SRC
    assert 'from backtest.strategies.ts_7AZ_96MA_flow_review import run' in SRC


def _engine_dict(name):
    """Literal value of a module-level dict in engine.py, without importing it."""
    tree = ast.parse(ENGINE)
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', None) == name:
            return ast.literal_eval(node.value)
    raise AssertionError(f'{name} not found in engine.py')


def test_execution_defaults_come_from_the_engine_table():
    # EXEC_REALISM is consumed at import, before strategy modules load, so it cannot live in this
    # file; it must be in engine._EXEC_DEFAULTS or a plain run silently books 0.15 %/side.
    assert 'EXEC_REALISM' in SRC
    cfg = _engine_dict('_EXEC_DEFAULTS')['ts_7AZ_96MA_flow_hold_trade']
    assert cfg['EXEC_REALISM'] == 'costs'
    assert cfg['BUY_SLIPPAGE_PCT'] == '0.005' and cfg['SELL_SLIPPAGE_PCT'] == '0.005'


def test_registered_in_engine():
    pins = _engine_dict('STRATEGY_PINS')
    assert 'ts_7AZ_96MA_flow_hold_trade' in pins
    entry = pins['ts_7AZ_96MA_flow_hold_trade']
    assert entry['FLOW_SIZE_SLOTS'] == '4' and entry['FLOW_MAX_POS_PCT'] == '0.25'
    # exit knobs must match the hold book, or this file would quietly reintroduce the churn
    for key in ('TRAILING_STOP_ENABLED', 'HOLD_SL_ADAPT', 'ER_EXIT_ENABLED'):
        assert entry[key] == 'false', key
