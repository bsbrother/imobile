"""Short index-future overlay (or ETF-put proxy) for the flow book.

A separate, lookahead-safe P&L overlay: on days when a trend-following short
trigger flags the index, hold a SHORT index position of fixed notional
`HEDGE_RATIO * INITIAL_CASH` and mark it to market daily. The resulting P&L is
added to the long book's realized equity (see engine period-report integration).

The short earns `-(index daily return)`; a daily cost (annualised premium /
financing) is charged while the hedge is held. Two triggers are provided:

  s7 = MA5 < MA20  AND  close < MA20          (death cross + below trend)
  s8 = close < MA20 AND MA20 falling AND close < MA10   (broken trend + falling)

This models a LINEAR short (index future). A bought-put overlay has the same
first-order delta with an extra floor and a higher theta cost — model that by
raising HEDGE_COST_ANNUAL. No futures basis/roll is modelled beyond the cost
knob; note that A-share index futures in down markets typically trade at a
discount, which is mildly favourable to a short, so a small cost knob is
conservative.

Not lookahead-safe caveat: signal(t) uses index data <= close(t); the short is
held and marked over day t+1 (standard daily MTM settlement).
"""
from __future__ import annotations

import os

import pandas as pd

from backtest import data_provider
from backtest.utils.trading_calendar import get_trading_days_before

HEDGE_INDEX = os.environ.get('FLOW_HEDGE_INDEX', os.getenv('HEDGE_INDEX', '000852.SH'))
HEDGE_TRIGGER = os.getenv('HEDGE_TRIGGER', 's7').strip().lower()
HEDGE_RATIO = float(os.getenv('HEDGE_RATIO', '0.5') or 0)
HEDGE_COST_ANNUAL = float(os.getenv('HEDGE_COST_ANNUAL', '0.06') or 0)
HEDGE_ENABLED = os.getenv('HEDGE_ENABLED', '').strip().lower() in ('1', 'true', 'yes')


def _short_series(index_code: str, start_date: str, end_date: str,
                  trigger: str) -> pd.DataFrame:
    warm = get_trading_days_before(start_date, 140)
    df = data_provider.get_index_data(index_code, warm, end_date)
    if df is None or len(df) < 25:
        return pd.DataFrame()
    df = df.sort_values('trade_date').reset_index(drop=True)
    c = df['close'].astype(float)
    ma5 = c.rolling(5).mean()
    ma10 = c.rolling(10).mean()
    ma20 = c.rolling(20).mean()
    ma20_fall = ma20.diff() < 0
    sig_s7 = (ma5 < ma20) & (c < ma20)
    sig_s8 = (c < ma20) & ma20_fall & (c < ma10)
    sig = sig_s8 if trigger == 's8' else sig_s7
    df['_sig'] = sig.shift(1).fillna(False)          # signal(t) => held during day t
    df['ret'] = c.pct_change()
    df['short_ret'] = (-df['ret']).where(df['_sig'], 0.0).fillna(0.0)
    df['held'] = df['_sig'].fillna(False)
    return df[(df['trade_date'] >= start_date) & (df['trade_date'] <= end_date)].reset_index(drop=True)


class HedgeOverlay:
    """Precomputes the cumulative overlay P&L and serves it by date (O(1))."""

    def __init__(self, index_code: str, start_date: str, end_date: str,
                 ratio: float, trigger: str, cost_annual: float, initial_cash: float):
        self.notional = ratio * initial_cash
        cost_daily = cost_annual / 252.0
        self._pnl: dict[str, float] = {}
        self.short_days = 0
        self.enabled = self.notional > 0
        if not self.enabled:
            return
        df = _short_series(index_code, start_date, end_date, trigger)
        mult = 1.0
        for _, row in df.iterrows():
            mult *= (1.0 + float(row['short_ret']))
            if bool(row['held']):
                mult *= (1.0 - cost_daily)
                self.short_days += 1
            self._pnl[str(row['trade_date'])] = self.notional * (mult - 1.0)

    def cumulative_pnl(self, date: str) -> float:
        if not self.enabled:
            return 0.0
        d = str(date)
        if d in self._pnl:
            return self._pnl[d]
        # Date beyond the available index data (provider lag / non-published days): carry
        # forward the last known cumulative P&L instead of snapping to 0 — returning 0 faked a
        # ¥63,750 loss on 2026-11-26/27 when CSI1000 data only ran through 11-25.
        if self._pnl:
            last = max(self._pnl)
            if d > last:
                return self._pnl[last]
        return 0.0
