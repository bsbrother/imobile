"""A switch run must hand the delegated arm its OWN .env section — values and scope.

The bug these pin: a switch run scopes every arm section out (its own section owns none),
so the turning arm traded at the engine default. Two distinct failures, both silent:

  1. width — cli.py sizes per_slot_cash from MAX_POS_<REGIME>, so a 2-slot arm bought
     ¥60k slices (a 12-slot book) while the engine log said "2 positions";
  2. exits — TAKE_PROFIT_PCT / TP_SKIP_REGIMES / SL_ENABLED / REVIEW_COMPOUND_SIZING live
     in the same section, so the arm also traded the default exits.

Measured before the fix (2025-01-20): ¥64,902/position vs ¥167,850 standalone; 2025-01-03:
the standalone took +8.0% on 301208.SZ while the switch kept holding. After the fix the
switch reproduced the standalone 2-slot run digit for digit on its first four sessions.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest import engine  # noqa: E402
from backtest.utils import strategy_env  # noqa: E402


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ('MAX_POS_BULL', 'MAX_POS_NORMAL', 'TAKE_PROFIT_PCT', 'TP_SKIP_REGIMES',
                strategy_env.SCOPED_OUT_MARK):
        monkeypatch.delenv(key, raising=False)
    yield


def test_exports_the_whole_section_not_just_the_book_size(monkeypatch):
    monkeypatch.setattr(strategy_env, 'section_values',
                        lambda s: {'MAX_POS_NORMAL': '2', 'TAKE_PROFIT_PCT': '0.04',
                                   'TP_SKIP_REGIMES': 'bear'})
    applied = engine._apply_delegate_section('ts_turning_point')

    assert applied['MAX_POS_NORMAL'] == '2'
    assert os.environ['MAX_POS_NORMAL'] == '2'
    assert os.environ['TAKE_PROFIT_PCT'] == '0.04'      # exits travel with the arm
    assert os.environ['TP_SKIP_REGIMES'] == 'bear'


def test_releases_the_keys_from_the_scoped_out_list(monkeypatch):
    """Children replay the parent's scoped-out list on import; exporting alone is undone."""
    monkeypatch.setattr(strategy_env, 'section_values',
                        lambda s: {'MAX_POS_NORMAL': '2', 'TAKE_PROFIT_PCT': '0.04'})
    monkeypatch.setenv(strategy_env.SCOPED_OUT_MARK, 'MAX_POS_NORMAL,TAKE_PROFIT_PCT,SL_ENABLED')

    engine._apply_delegate_section('ts_turning_point')

    remaining = os.environ[strategy_env.SCOPED_OUT_MARK].split(',')
    assert 'MAX_POS_NORMAL' not in remaining and 'TAKE_PROFIT_PCT' not in remaining
    assert 'SL_ENABLED' in remaining            # not this delegate's key — still scoped out


def test_clears_the_marker_when_nothing_is_left_scoped_out(monkeypatch):
    monkeypatch.setattr(strategy_env, 'section_values', lambda s: {'MAX_POS_NORMAL': '2'})
    monkeypatch.setenv(strategy_env.SCOPED_OUT_MARK, 'MAX_POS_NORMAL')

    engine._apply_delegate_section('ts_turning_point')

    assert strategy_env.SCOPED_OUT_MARK not in os.environ


def test_delegate_without_a_section_changes_nothing(monkeypatch):
    monkeypatch.setattr(strategy_env, 'section_values', lambda s: {})
    monkeypatch.setenv(strategy_env.SCOPED_OUT_MARK, 'MAX_POS_NORMAL')

    assert engine._apply_delegate_section('ts_7AZ_96MA_flow_review') == {}
    assert os.environ[strategy_env.SCOPED_OUT_MARK] == 'MAX_POS_NORMAL'


def test_release_scoped_out_is_exact():
    env = {strategy_env.SCOPED_OUT_MARK: 'A,B,C'}
    strategy_env.release_scoped_out(['B'], environ=env)
    assert env[strategy_env.SCOPED_OUT_MARK] == 'A,C'
    strategy_env.release_scoped_out(['A', 'C'], environ=env)
    assert strategy_env.SCOPED_OUT_MARK not in env
