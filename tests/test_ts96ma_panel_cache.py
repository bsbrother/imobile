"""ts_96MA rolling panel cache: the view must equal what the provider would return.

The cache exists because get_bulk_ohlcv_by_date_range() rebuilds {code: DataFrame} from
~1.5M rows per session (measured 4 min on the 2025-08 flow months). The risk it introduces
is a view that is not exactly the provider's: one bar too many is look-ahead, one bar too
few silently fails the 280-day gate. These tests pin the window, the dtypes and the
no-future-bar rule with a fake provider, so they run in milliseconds.
"""
import sys
import os

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest.strategies import ts_96MA as m  # noqa: E402

DATES = [f'2025{m:02d}{d:02d}' for m in range(1, 4) for d in (2, 3, 6, 7, 9, 10)]  # 18 days


def _fake_bulk(dates, codes=('000001.SZ', '600000.SH')):
    """What the provider returns: {code: DataFrame} sorted by trade_date."""
    out = {}
    for i, code in enumerate(codes):
        rows = [{'ts_code': code, 'trade_date': d, 'open': 10.0 + i, 'high': 11.0 + i,
                 'low': 9.0 + i, 'close': 10.5 + i, 'pre_close': 10.4 + i,
                 'vol': 1000.0, 'amount': 2000.0} for d in dates]
        out[code] = pd.DataFrame(rows)
    return out


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
    monkeypatch.setattr(m, 'TS96_PANEL_CACHE', False, raising=False)
    monkeypatch.setattr(m, 'TS96_HEADROOM', 0, raising=False)
    yield


def test_view_matches_the_provider(monkeypatch):
    monkeypatch.setattr(m.data_provider, 'get_bulk_ohlcv_by_date_range',
                        lambda s, e: _fake_bulk([d for d in DATES if s <= d <= e]))
    got = m.load_bulk_ohlcv(DATES[0], DATES[-1])
    want = _fake_bulk(DATES)
    assert sorted(got) == sorted(want)
    for code in want:
        pd.testing.assert_frame_equal(got[code].reset_index(drop=True),
                                      want[code].reset_index(drop=True), check_dtype=False)


def test_no_bar_after_the_reference_date(monkeypatch):
    """A bar after end_date would be look-ahead — the cache stores longer than it serves."""
    monkeypatch.setattr(m.data_provider, 'get_bulk_ohlcv_by_date_range',
                        lambda s, e: _fake_bulk([d for d in DATES if s <= d <= e]))
    cut = DATES[6]
    got = m.load_bulk_ohlcv(DATES[0], cut)
    for code, df in got.items():
        assert df['trade_date'].max() <= cut, code
        assert list(df['trade_date']) == sorted(df['trade_date'])


def test_rows_are_numeric(monkeypatch):
    """A cached pickle round-trip must not turn prices into objects/strings."""
    monkeypatch.setattr(m.data_provider, 'get_bulk_ohlcv_by_date_range',
                        lambda s, e: _fake_bulk([d for d in DATES if s <= d <= e]))
    got = m.load_bulk_ohlcv(DATES[0], DATES[-1])
    for df in got.values():
        for col in ('open', 'high', 'low', 'close', 'vol', 'amount'):
            assert pd.api.types.is_numeric_dtype(df[col]), col


def test_long_frame_dedupes_and_fills_missing_columns():
    bulk = _fake_bulk(DATES[:2])
    bulk['000001.SZ'] = pd.concat([bulk['000001.SZ'], bulk['000001.SZ']], ignore_index=True)
    del bulk['600000.SH']['pre_close']
    long = m._bulk_to_long(bulk)
    assert len(long) == 4                                   # 2 codes x 2 dates, duplicate dropped
    assert set(m.TS96_PANEL_COLS) <= set(long.columns)
    assert long[long['ts_code'] == '600000.SH']['pre_close'].isna().all()


def test_empty_provider_returns_empty(monkeypatch):
    monkeypatch.setattr(m.data_provider, 'get_bulk_ohlcv_by_date_range', lambda s, e: {})
    assert m.load_bulk_ohlcv(DATES[0], DATES[-1]) == {}
