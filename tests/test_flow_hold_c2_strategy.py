"""ts_7AZ_96MA_flow_hold_hold5_bear_c2: the record arm, runnable as a plain CLI strategy.

The name is deliberately identical to the results dir it produces
(`20260101_20261031_ts_7AZ_96MA_flow_hold_hold5_bear_c2`), so the command that re-runs it drops its
output straight back where the measured numbers came from.
"""
import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
FILE = ROOT / 'backtest' / 'strategies' / 'ts_7AZ_96MA_flow_hold_hold5_bear_c2.py'
SRC = FILE.read_text()
ENGINE = (ROOT / 'backtest' / 'engine.py').read_text()


def test_pins_two_names_and_the_bear_gate():
    assert "os.environ.setdefault('FLOW_SIZE_SLOTS', '2')" in SRC
    assert "os.environ.setdefault('FLOW_MAX_POS_PCT', '0.55')" in SRC
    assert "os.environ.setdefault('FLOW_SKIP_REGIMES', 'bear')" in SRC


def test_keeps_the_hold_exit_contract():
    # importing the hold module is what applies the no-churn exits
    assert 'import backtest.strategies.ts_7AZ_96MA_flow_hold' in SRC


def _engine_dict(name):
    tree = ast.parse(ENGINE)
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', None) == name:
            return ast.literal_eval(node.value)
    raise AssertionError(f'{name} not found in engine.py')


def test_registered_and_runnable_by_name():
    assert 'ts_7AZ_96MA_flow_hold_hold5_bear_c2.py' in ENGINE
    pins = _engine_dict('STRATEGY_PINS')['ts_7AZ_96MA_flow_hold_hold5_bear_c2']
    assert pins['FLOW_SIZE_SLOTS'] == '2' and pins['FLOW_MAX_POS_PCT'] == '0.55'


def test_exec_realism_default_is_attached_to_the_name():
    assert _engine_dict('_EXEC_DEFAULTS')['ts_7AZ_96MA_flow_hold_hold5_bear_c2']['EXEC_REALISM'] == 'costs'


def test_names_are_in_the_engine_allowlists():
    # LHB guard, _review_src allowlist and argparse choices each keep their own list
    assert ENGINE.count("'ts_7AZ_96MA_flow_hold_hold5_bear_c2'") >= 4