"""FLOW_SKIP_REGIMES: the pick gate that withholds NEW entries in chosen regimes.

Contract (matches ts_turning_point's TP_SKIP_REGIMES):
  - unset / empty  -> every regime trades (shipped behaviour, a no-op)
  - set            -> the picker writes an EMPTY pick file for those regimes; the engine keeps
                      running its exit rules on whatever is already held
"""
import importlib

import pytest

import backtest.strategies.ts_7AZ_96MA_flow_v2 as flow


@pytest.fixture
def reload_with(monkeypatch):
    """Reload the module with the given env so the module-level set is rebuilt."""
    def _reload(**env):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        return importlib.reload(flow)
    yield _reload
    monkeypatch.undo()
    importlib.reload(flow)


def test_default_is_a_no_op(monkeypatch):
    monkeypatch.delenv('FLOW_SKIP_REGIMES', raising=False)
    mod = importlib.reload(flow)
    assert mod.FLOW_SKIP_REGIMES == set()
    # even in a bear tape, an empty gate must not block picks
    monkeypatch.setattr(mod, '_detect_regime_cached', lambda d: 'bear')
    assert mod._regime_gate('20261009') is False


def test_bear_gate_blocks_bear_only(monkeypatch, reload_with):
    mod = reload_with(FLOW_SKIP_REGIMES='bear')
    assert mod.FLOW_SKIP_REGIMES == {'bear'}
    monkeypatch.setattr(mod, '_detect_regime_cached', lambda d: 'bear')
    assert mod._regime_gate('20261009') is True

    monkeypatch.setattr(mod, '_detect_regime_cached', lambda d: 'bull')
    assert mod._regime_gate('20260506') is False

    monkeypatch.setattr(mod, '_detect_regime_cached', lambda d: 'normal')
    assert mod._regime_gate('20260310') is False


def test_multiple_regimes_and_whitespace(monkeypatch, reload_with):
    mod = reload_with(FLOW_SKIP_REGIMES=' bear , VOLATILE ')
    assert mod.FLOW_SKIP_REGIMES == {'bear', 'volatile'}
    monkeypatch.setattr(mod, '_detect_regime_cached', lambda d: 'volatile')
    assert mod._regime_gate('20260101') is True


def test_gate_writes_an_empty_pick_file(tmp_path, monkeypatch):
    """The gate must still leave a well-formed pick file: the engine reads it as 'no buys'."""
    mod = importlib.reload(flow)
    out = tmp_path / 'picks.json'
    monkeypatch.setenv('PICK_OUTPUT', str(out))
    mod._write_output(__import__('pandas').DataFrame())
    import json
    assert json.loads(out.read_text())['selected_stocks'] == []


def test_gate_runs_inside_the_production_entry_path(monkeypatch, reload_with):
    """ts_7AZ_96MA_flow_review.py imports _apply_flow_filter_v2 and never runs v2's __main__,
    so the gate must be inside the filter — that is what the first two A/Bs got wrong."""
    import pandas as pd
    mod = reload_with(FLOW_SKIP_REGIMES='bear')
    monkeypatch.setattr(mod, '_detect_regime_cached', lambda d: 'bear')
    df = pd.DataFrame({'ts_code': ['600000.SH', '000001.SZ'], 'rank': [1, 2]})
    out = mod._apply_flow_filter_v2(df, '20261009')
    assert out is not None and out.empty
    # and it must not touch the book on a non-skipped regime
    monkeypatch.setattr(mod, '_detect_regime_cached', lambda d: 'bull')
    out2 = mod._apply_flow_filter_v2(df, '20260506')
    assert out2 is not None and not out2.empty
