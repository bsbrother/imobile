"""FLOW_MAX_DD20: the failed-momentum gate.

Contract:
  - unset / 0 -> no-op (shipped behaviour)
  - N > 0     -> drop a pick whose close is more than N% below its own 20-day high
                 (computed from bars up to the reference date only)
  - missing history is NEUTRAL: keep the pick, never invent a rejection
"""
import importlib

import pandas as pd
import pytest

import backtest.strategies.ts_7AZ_96MA_flow_v2 as flow


@pytest.fixture
def reload_with(monkeypatch):
    def _reload(**env):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        return importlib.reload(flow)
    yield _reload
    monkeypatch.undo()
    importlib.reload(flow)


def _wire(monkeypatch, mod, dd_by_code):
    """Make the filter cheap and deterministic: no LHB, no volume boost, fixed dd20."""
    monkeypatch.setattr(mod, '_detect_regime_cached', lambda d: 'bull')
    monkeypatch.setattr(mod, '_load_lhb_inst', lambda: pd.DataFrame({'x': [1]}))
    monkeypatch.setattr(mod, '_institutional_flow', lambda code6, ref, ts: 0.0)
    if hasattr(mod, '_dragon_net_buy_ratio'):
        monkeypatch.setattr(mod, '_dragon_net_buy_ratio', lambda *a, **k: None)
    monkeypatch.setattr(mod, '_volume_boost', lambda *a, **k: 0.0)
    mod._failed_momentum_cache.clear()
    monkeypatch.setattr(mod, '_dd20_pct', lambda ts, ref: dd_by_code.get(ts))


def test_default_is_off(monkeypatch):
    monkeypatch.delenv('FLOW_MAX_DD20', raising=False)
    mod = importlib.reload(flow)
    assert mod.FLOW_MAX_DD20 == 0.0


def test_gate_drops_only_the_broken_names(monkeypatch, reload_with):
    mod = reload_with(FLOW_MAX_DD20='5')
    assert mod.FLOW_MAX_DD20 == 5.0
    df = pd.DataFrame({'ts_code': ['600000.SH', '000001.SZ', '600519.SH'], 'score': [9, 8, 7]})
    _wire(monkeypatch, mod, {'600000.SH': -1.2, '000001.SZ': -12.0, '600519.SH': None})
    out = mod._apply_flow_filter_v2(df, '20260302')
    kept = set(out['ts_code'])
    assert '000001.SZ' not in kept          # 12% below its high -> dropped
    assert '600000.SH' in kept              # near the high -> kept
    assert '600519.SH' in kept              # no history -> neutral, kept


def test_threshold_is_inclusive_at_the_boundary(monkeypatch, reload_with):
    mod = reload_with(FLOW_MAX_DD20='5')
    df = pd.DataFrame({'ts_code': ['600000.SH'], 'score': [1]})
    _wire(monkeypatch, mod, {'600000.SH': -5.0})
    assert not mod._apply_flow_filter_v2(df, '20260302').empty   # exactly -5% survives
    _wire(monkeypatch, mod, {'600000.SH': -5.01})
    assert mod._apply_flow_filter_v2(df, '20260302').empty


def test_helper_math_and_truncation(monkeypatch):
    """20-session closing high, and bars AFTER the reference date must not leak in."""
    mod = importlib.reload(flow)
    dates = [f'202601{i:02d}' for i in range(1, 31)]
    closes = [10.0] * 20 + [11.0, 10.45] + [99.0] * 8     # a post-ref spike that must be ignored
    frame = pd.DataFrame({'trade_date': dates, 'close': closes})
    monkeypatch.setattr(mod, 'get_trading_days_before', lambda d, n: '20260101')
    monkeypatch.setattr(mod.data_provider, 'get_ohlcv_data', lambda ts, s, e: frame)
    mod._failed_momentum_cache.clear()
    dd = mod._dd20_pct('600000.SH', '20260122')
    # window = last 20 closes up to 20260122 -> high 11.0, close 10.45
    assert dd == pytest.approx((10.45 / 11.0 - 1) * 100, abs=1e-6)


def test_helper_returns_none_without_history(monkeypatch):
    mod = importlib.reload(flow)
    frame = pd.DataFrame({'trade_date': ['20260101', '20260102'], 'close': [10.0, 10.1]})
    monkeypatch.setattr(mod, 'get_trading_days_before', lambda d, n: '20260101')
    monkeypatch.setattr(mod.data_provider, 'get_ohlcv_data', lambda ts, s, e: frame)
    mod._failed_momentum_cache.clear()
    assert mod._dd20_pct('600000.SH', '20260102') is None
