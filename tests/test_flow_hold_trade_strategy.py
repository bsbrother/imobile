"""ts_7AZ_96MA_flow_hold_trade: the hold book with the sizing/liquidity rules that make it executable.

The strategy adds no signal — selection and the 5-session clock come from ts_7AZ_96MA_flow_hold.
What is asserted here is the contract: it pins the four tradability knobs, it does not silently
change the exit contract, and it is registered everywhere the engine looks a strategy up.
"""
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


def test_documented_that_exec_realism_cannot_be_pinned():
    assert 'EXEC_REALISM' in SRC
    assert 'reads it at import time' in SRC


def test_registered_in_engine():
    assert 'ts_7AZ_96MA_flow_hold_trade' in ENGINE
    assert "'ts_7AZ_96MA_flow_hold_trade': {'FLOW_SIZE_SLOTS': '4'" in ENGINE
    # exit knobs must match the hold book, or this file would quietly reintroduce the churn
    body = re.search(r"'ts_7AZ_96MA_flow_hold_trade': \{(.*?)\},\n\}", ENGINE, re.S).group(1)
    for key in ('TRAILING_STOP_ENABLED', 'HOLD_SL_ADAPT', 'ER_EXIT_ENABLED'):
        assert f"'{key}': 'false'" in body, key