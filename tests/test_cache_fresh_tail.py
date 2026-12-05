"""A multi-day cache hit must never hide a missing newest bar.

Regression for the 2026-12-04 pick: the multi-day cache accepted a range that
was 95% complete but ended one session early, so the live planner priced
603893 off 2026-12-02 (¥233) instead of 2026-12-03 (¥220) and derived a
pullback limit that could not fill.
"""
import pandas as pd
import pytest

from backtest.data.sqlite_cache import SQLiteDataCache
from backtest.utils.trading_calendar import get_trading_days_between


@pytest.fixture()
def cache(tmp_path):
    return SQLiteDataCache(str(tmp_path / "cache.db"))


def _rows(sym, dates):
    return pd.DataFrame({
        "ts_code": [sym] * len(dates),
        "trade_date": list(dates),
        "open": [1.0] * len(dates),
        "close": [1.0] * len(dates),
    })


def test_missing_tail_is_a_cache_miss(cache):
    dates = get_trading_days_between("20261120", "20261204")[:10]
    sym = "603893.SH"
    key = f"ohlcv_data_{sym}_{dates[0]}_{dates[-1]}"

    cache.set(key, _rows(sym, dates[:-1]))          # 9/10 = 90%
    assert cache.get(key) is None

    cache.set(f"ohlcv_data_{sym}_{dates[-1]}_{dates[-1]}",
              _rows(sym, [dates[-1]]))
    got = cache.get(key)
    assert got is not None
    assert str(got["trade_date"].iloc[-1]) == dates[-1]


def test_old_holes_still_tolerated(cache):
    """A genuine mid-window hole (suspension) must not disable the cache."""
    dates = get_trading_days_between("20261120", "20261204")[:10]
    sym = "600000.SH"
    key = f"ohlcv_data_{sym}_{dates[0]}_{dates[-1]}"

    cache.set(key, _rows(sym, dates[:-2] + [dates[-1]]))  # 9/10, tail present
    got = cache.get(key)
    assert got is not None
    assert str(got["trade_date"].iloc[-1]) == dates[-1]
